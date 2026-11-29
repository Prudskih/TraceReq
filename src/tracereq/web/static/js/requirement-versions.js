'use strict';
window.RequirementVersions = {
    initialVersion(requirement, proposals, revisions, revisionId) {
        if (revisionId !== undefined && revisionId !== null) {
            const revision = revisions.find(item => item.id === Number(revisionId));
            if (!revision) throw new Error('Указанная редакция требования не найдена.');
            if (revision.id === requirement.active_revision_id) return 'active';
            if (!proposals.some(item => item.id === revision.proposal_id)) {
                throw new Error('Версия указанной редакции не найдена.');
            }
            return String(revision.proposal_id);
        }
        return requirement.active_revision_id ? 'active' : String(requirement.primary_proposal_id || proposals[0]?.id);
    }
};
