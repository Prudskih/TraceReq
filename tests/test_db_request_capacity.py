"""Connection waiters must leave worker threads available to active requests."""

import asyncio

import httpx
import pytest
from anyio import Semaphore, to_thread
from fastapi.responses import StreamingResponse
from sqlalchemy import create_engine

from tracereq.infrastructure.persistence.migration import upgrade_database
from tracereq.web.app import create_app
from tracereq.web.dependencies import UowDependency


def test_more_requests_than_threads_and_connections(migrated_settings, login_client):
    upgrade_database(migrated_settings)
    app = create_app(migrated_settings)

    async def exercise():
        async with app.router.lifespan_context(app):
            factory = app.state.session_factory
            original = factory.kw['bind']
            small = create_engine(
                original.url,
                pool_size=1,
                max_overflow=0,
                pool_timeout=1,
                connect_args={'check_same_thread': False}
                if original.dialect.name == 'sqlite'
                else {},
            )
            factory.configure(bind=small)
            app.state.db_request_slots = Semaphore(1)
            workers = to_thread.current_default_thread_limiter()
            previous = workers.total_tokens
            try:
                workers.total_tokens = 2
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url='http://test'
                ) as client:
                    login_client(app, client)
                    responses = await asyncio.gather(
                        *(client.get('/api/projects') for _ in range(12))
                    )
                    assert all(response.status_code == 200 for response in responses)
                    assert small.pool.checkedout() == 0
                    assert app.state.db_request_slots.value == 1
            finally:
                workers.total_tokens = previous
                factory.configure(bind=original)
                small.dispose()

    asyncio.run(exercise())


def test_capacity_is_released_on_cancellation_errors_and_before_streaming(app):
    async def exercise():
        entered = asyncio.Event()
        body = asyncio.Event()
        finish = asyncio.Event()

        @app.get('/hold')
        async def hold(_uow: UowDependency):
            entered.set()
            await finish.wait()

        @app.get('/stream')
        async def stream(_uow: UowDependency):
            async def chunks():
                body.set()
                await finish.wait()
                yield b'done'

            return StreamingResponse(chunks())

        async with app.router.lifespan_context(app):
            slots = app.state.db_request_slots = Semaphore(1)
            async with (
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url='http://test'
                ) as client,
                asyncio.timeout(10),
            ):
                active = asyncio.create_task(client.get('/hold'))
                await entered.wait()
                assert slots.value == 0
                waiting = asyncio.create_task(client.get('/api/projects'))
                while not slots.statistics().tasks_waiting:
                    await asyncio.sleep(0)
                waiting.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
                active.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await active
                assert slots.value == 1

                download = asyncio.create_task(client.get('/stream'))
                await body.wait()
                assert (await client.get('/api/projects')).status_code == 401
                assert slots.value == 1
                finish.set()
                assert (await download).content == b'done'

    asyncio.run(exercise())
