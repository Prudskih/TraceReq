"""Окончательное удаление требования и обработка истёкших сроков архива."""

from datetime import datetime

from tracereq.application.ports import UnitOfWork


def stage_requirement_deletion(uow: UnitOfWork, requirement_id: int) -> None:
    # These legacy foreign keys have no cascade. The other dependents cascade from the parent.
    uow.links.delete_for_requirements([requirement_id])
    uow.history.delete_for_requirements([requirement_id])
    uow.requirements.delete(requirement_id)


def purge_archive_batch(uow: UnitOfWork, cutoff: datetime, limit: int) -> int:
    candidates = uow.requirements.expired_archive_ids(cutoff, limit)
    # Use the same lock order as project deletion and link operations.
    for requirement_id in sorted(candidates):
        if uow.requirements.lock_expired_archive(requirement_id, cutoff):
            stage_requirement_deletion(uow, requirement_id)
    uow.commit()
    return len(candidates)
