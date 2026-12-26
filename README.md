# TraceReq

**Управление требованиями и трассировка изменений**


[Быстрый старт](#быстрый-старт) · [Первый вход](#первый-вход) · [Интеграции](#интеграции) · [Разработка](#разработка)


## Быстрый старт

Для локального запуска нужен Docker с Compose. Освободите порты **5000** и **8080**. В корне новой установки один раз создайте `.env`.

```sh
docker compose -f compose.init.yaml run --rm init
```

Если установлен Python 3.11 или новее, вместо этой команды можно выполнить `python tools/init_env.py`. Генератор создаёт независимые случайные пароли для обеих баз и администратора Keycloak, секрет клиента OIDC и ключ подписи cookie. Повторный запуск сохраняет существующий файл и завершается с сообщением об отказе от перезаписи.

**При обновлении существующей установки** сохраните `.env` и пропустите инициализацию. Для замены прежних значений см. [смену паролей](#смена-паролей). Если файл утерян, восстановите его из резервной копии. Новые случайные пароли не откроют существующие базы.

Запустите приложение и проверьте состояние контейнеров.

```sh
docker compose --profile postgres up -d --build app-postgres
docker compose --profile postgres ps -a
```

Compose запустит PostgreSQL, Redis и Keycloak, применит миграции и поднимет [TraceReq](http://localhost:5000).

При первом запуске Keycloak создаёт схему базы данных и импортирует настройки realm. Docker проверяет готовность каждые 5 секунд. TraceReq стартует, как только Keycloak ответит HTTP 200 на `/health/ready` и будут готовы остальные сервисы. Первые 5 минут отведены на запуск Keycloak. Если он готов раньше, ждать окончания этого срока не нужно.

Сервис `migrate-postgres` выполняется один раз при запуске. Статус `Exited (0)` означает, что миграции прошли успешно.

> [!IMPORTANT]
> Keycloak работает в режиме `start-dev`. Порты опубликованы только на этом компьютере. Для доступа извне настройте HTTPS и переведите Keycloak в рабочий режим. Храните `.env`, `.env.next` и резервные копии в закрытом месте. Вывод `docker compose config` может содержать пароли.

## Первый вход

В новой установке нет пользователей TraceReq. Учётная запись администратора Keycloak нужна только для настройки доступа.

1. Откройте [консоль Keycloak](http://localhost:8080/admin/). Для первого входа возьмите логин из `KEYCLOAK_ADMIN_USERNAME` и пароль из `KEYCLOAK_ADMIN_PASSWORD` в вашем `.env`.
2. Переключитесь из `master` в **tracereq**. В разделе **Users -> Create new user** задайте логин и сохраните пользователя.
3. В **Credentials -> Set password** задайте пароль. Если оставить **Temporary** включённым, при первом входе Keycloak попросит его сменить.
4. В **Role mapping ->Assign role** найдите клиентские роли **tracereq-web** и назначьте **system_admin**.
5. Откройте [TraceReq](http://localhost:5000) в приватном окне и войдите под новым пользователем. Нажмите **Создать проект**.

Создатель проекта автоматически входит в его состав. Проектные роли назначаются отдельно в разделе **Участники**.

### Сеансы и повторный вход

При работе TraceReq автоматически обновляет подтверждение личности через Keycloak. Сеанс длится до 12 часов (`SESSION_MAX_AGE=43200`) и завершается через час бездействия (`SESSION_IDLE_TIMEOUT=3600`).

### Остановка и повторный запуск

```sh
docker compose --profile postgres stop
docker compose --profile postgres up -d app-postgres
```

Проекты и учётные записи хранятся в отдельных томах PostgreSQL. Redis сохраняет зашифрованные данные продления в своём томе. Команда `down -v` удалит все эти тома вместе с данными.

После первого успешного ответа или окончания пяти минут три неудачные проверки подряд переводят контейнер Keycloak в состояние `unhealthy`. Если Compose остановил запуск приложения, проверьте журналы. Когда Keycloak будет в состоянии `healthy`, повторите команду запуска из этого раздела.

```sh
docker compose --profile postgres logs --tail=100 app-postgres migrate-postgres keycloak redis
```

### Смена паролей

Эта процедура рассчитана на стандартную локальную установку Compose с существующим `.env` и томами PostgreSQL. До начала сделайте резервные копии обеих баз и `.env`. Выберите время, когда пользователи могут выйти из приложения. Проверьте, что одноимённые переменные оболочки не перекрывают настройки файла.

1. С действующим `.env` запустите `docker compose --profile postgres up -d --wait postgres redis keycloak`. Убедитесь, что можете войти в консоль Keycloak, затем остановите приложение командой `docker compose --profile postgres stop app-postgres`.
2. Выполните `docker compose -f compose.init.yaml run --rm init --prepare-rotation` или `python tools/init_env.py --prepare-rotation`. Генератор создаст `.env.next` с новыми паролями, согласованными адресами PostgreSQL и ключом cookie. Настройки интеграций сохранятся. Поле `OIDC_CLIENT_SECRET` останется пустым до следующего шага. Сами учётные записи пока не изменятся.
3. В консоли Keycloak в realm **tracereq** откройте **Clients → tracereq-web → Credentials**. Нажмите **Regenerate** и сразу сохраните новый секрет в `OIDC_CLIENT_SECRET` файла `.env.next`.
4. В realm **master** откройте **Users → ваш администратор → Credentials → Reset password**. Установите `KEYCLOAK_ADMIN_PASSWORD` из нового файла и отключите **Temporary**. Проверьте вход в приватном окне, затем остановите Keycloak командой `docker compose --profile postgres stop keycloak`.
5. Выполните команды ниже. На запросы первой команды дважды введите `POSTGRES_PASSWORD` из `.env.next`. Для второй используйте `KEYCLOAK_DB_PASSWORD` из этого же файла. В саму команду пароль не вставляйте.

    ```sh
    docker compose --profile postgres exec postgres psql -U tracereq -d tracereq -c "\password tracereq"
    docker compose --profile postgres exec keycloak-db psql -U keycloak -d keycloak -c "\password keycloak"
    ```

6. Проверьте настройки командой `docker compose --env-file .env.next --profile postgres config --quiet`. После успешной проверки замените `.env` содержимым `.env.next`. Выполните `docker compose --profile postgres up -d --build --force-recreate app-postgres`. Дождитесь готовности сервисов, войдите заново и проверьте доступ к прежним проектам. Уберите временную копию секретов.

Если смена прервалась, проверьте, какие значения уже применены в PostgreSQL и Keycloak. Возврат старого `.env` сам по себе их не отменит. Согласуйте значения с сервисами или восстановите обе базы и соответствующий файл из резервных копий. Сохраните действующие `JIRA_TOKEN_KEY` и `GIT_TOKEN_KEY` для чтения ранее зашифрованных токенов. Не используйте `down -v`.

## Интеграции

Для работы с требованиями, графом и матрицей внешние интеграции не нужны. Параметры подключения собраны в [`.env.example`](.env.example).

| Интеграция | Возможности | Настройки |
| --- | --- | --- |
| Jira Cloud | Связи требований с задачами | `JIRA_CLIENT_ID`, `JIRA_CLIENT_SECRET`, `JIRA_TOKEN_KEY` |
| Git | Контекст из репозиториев проекта для анализа изменений | `GIT_TOKEN_KEY` для хранения токенов |
| OpenCode | Анализ требований и предлагаемых изменений | `OPENCODE_BASE_URL` и параметры авторизации шлюза |

## Разработка

Сервер написан на Python и FastAPI. Данные хранятся в PostgreSQL, схемой управляет Alembic. Интерфейс использует шаблоны Jinja2 и JavaScript без отдельной сборки.

Для запуска тестов установите Python 3.11 или новее. Создайте и активируйте виртуальное окружение, затем выполните

```sh
python -m pip install -c constraints.txt -e ".[test,dev]"
python -m pip check
python -m pytest -q
```

Интеграционные тесты используют переменную окружения `TRACEREQ_TEST_POSTGRES_URL`. Укажите адрес отдельной тестовой базы в формате `postgresql+psycopg://<user>:<password>@localhost:5432/tracereq_test`. Пользователю базы нужно право создавать схемы.

Для тестов продления сеанса задайте `TRACEREQ_TEST_REDIS_URL` отдельного Redis. Для проверки реального входа также укажите `TRACEREQ_TEST_KEYCLOAK_URL` тестового Keycloak с импортированным realm. Для входа в тестовый realm экспортируйте его `KEYCLOAK_ADMIN_PASSWORD` и `OIDC_CLIENT_SECRET`. Если имя администратора отличается от `admin`, укажите `KEYCLOAK_ADMIN_USERNAME`.

Для тестов интерфейса нужен Node.js.
```sh
node --test tests/frontend/*.test.cjs
```

### Версии зависимостей

В `pyproject.toml` указаны допустимые версии библиотек и точная версия сборщика setuptools. В [constraints.txt](constraints.txt) закреплены версии прямых и транзитивных зависимостей приложения, тестов и инструментов разработки.

Для установки приложения без инструментов разработки выполните из корня проекта

```sh
python -m pip install -r requirements.txt
```

Этот способ установки, `run_app.py` и сборка Docker используют один файл `constraints.txt`. Если устанавливаете пакет напрямую через pip, укажите `-c constraints.txt`, иначе pip сможет выбрать другие версии.

**Обновление пакетов.** После изменения зависимостей в `pyproject.toml` пересоберите список из корня проекта. Для генерации использован uv 0.14.0. При обычной установке приложения uv не требуется.

```sh
uv pip compile pyproject.toml --all-extras --universal --python-version 3.11 --output-file constraints.txt
```

### Навигация по коду

- [domain](src/tracereq/domain/) - требования, роли и правила предметной области.
- [application](src/tracereq/application/) - сценарии работы с проектами, редакциями и согласованиями.
- [infrastructure](src/tracereq/infrastructure/) - хранение данных, миграции и внешние сервисы.
- [web](src/tracereq/web/) - HTTP-маршруты, шаблоны и клиентский код.
- [tests](tests/) -серверные и клиентские проверки.
