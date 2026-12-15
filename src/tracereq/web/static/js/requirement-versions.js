'use strict';
window.RequirementVersions = {
    initialVersion(requirement, proposals, revisions, revisionId, version) {
        if (revisionId !== undefined && revisionId !== null) {
            const revision = revisions.find(item => item.id === Number(revisionId));
            if (!revision) throw new Error('Указанная редакция требования не найдена.');
            if (revision.id === requirement.active_revision_id && (!version || version === 'active')) return 'active';
            if (version && version !== 'active' && Number(version) !== revision.proposal_id) {
                throw new Error('Редакция не относится к указанному предложению.');
            }
            if (!proposals.some(item => item.id === revision.proposal_id)) {
                throw new Error('Версия указанной редакции не найдена.');
            }
            return String(revision.proposal_id);
        }
        if (version) {
            if (version === 'active' ? !requirement.active_revision_id : !proposals.some(item => String(item.id) === String(version))) {
                throw new Error('Указанная версия требования не найдена.');
            }
            return String(version);
        }
        return requirement.active_revision_id ? 'active' : String(requirement.primary_proposal_id || proposals[0]?.id);
    },
    link(origin, projectId, requirementId, revisionId) {
        return new URL(`/project/${projectId}/requirements/${requirementId}?revision=${revisionId}`, origin).href;
    },
    nextStep(proposal, revision, rounds, permissions, isActive) {
        if (revision.id !== proposal.head_revision_id) return 'Выбрана прежняя редакция. Для действий откройте последнюю редакцию предложения.';
        const round = rounds.find(item => item.state === 'open' && item.revision_id === revision.id);
        if (round) return `Раунд #${round.id} открыт. Решения участников доступны на вкладке «Согласование».`;
        if (isActive) return 'Эта редакция действует в проекте.';
        switch (proposal.review_state) {
            case 'analyst_review':
            case 'change_review':
                return permissions.includes('review_requirement') ? 'Рассмотрите предложение на вкладке «Согласование».' : 'Предложение передано аналитику на рассмотрение.';
            case 'returned':
                return 'Причина возврата указана на вкладке «Согласование». После исправления сохраните новую редакцию.';
            case 'review_rejected':
                return 'Аналитик отклонил предложение. Для повторной подачи нужно новое предложение.';
            case 'reviewed':
            case 'draft':
            case 'change_escalated':
                return permissions.includes('start_approval') ? 'Проверьте режим и участников на вкладке «Согласование».' : 'Настройки и ход согласования доступны на вкладке «Согласование».';
            default: return '';
        }
    }
};
