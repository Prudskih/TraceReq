'use strict';

(() => {
    const archive = document.getElementById('requirementArchive');
    if (!archive) return;

    const projectId = archive.dataset.projectId;
    const errorPanel = document.getElementById('archiveError');
    const dateFormat = new Intl.DateTimeFormat('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
    for (const time of archive.querySelectorAll('time')) {
        time.textContent = dateFormat.format(new Date(time.dateTime));
    }

    archive.addEventListener('click', async event => {
        const button = event.target.closest('button[data-archive-action]');
        if (!button || button.disabled) return;
        const row = button.closest('tr');
        const id = row.dataset.requirementId;
        const deleting = button.dataset.archiveAction === 'delete';
        if (deleting && !window.confirm(`Удалить требование #${id} навсегда? Все редакции, решения, комментарии и связи будут удалены. Восстановление невозможно. Другие требования и задачи Jira сохранятся.`)) return;

        const buttons = row.querySelectorAll('button');
        buttons.forEach(item => { item.disabled = true; });
        errorPanel.hidden = true;
        const requirementUrl = `/api/projects/${projectId}/requirements/${id}`;
        try {
            const response = await window.TraceReqAuth.fetch(
                deleting ? requirementUrl : `${requirementUrl}/restore`,
                {method: deleting ? 'DELETE' : 'POST'}
            );
            if (!response.ok) {
                const data = await response.json();
                throw new Error(data.error || 'Не удалось выполнить действие.');
            }
            if (deleting) window.location.reload();
            else window.location.assign(`/project/${projectId}/requirements/${id}`);
        } catch (error) {
            errorPanel.textContent = error.message;
            errorPanel.hidden = false;
            buttons.forEach(item => { item.disabled = false; });
        }
    });
})();
