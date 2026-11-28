window.RequirementEscalations = {
    async mount(parent, requirement) {
        const root = document.createElement('section'); root.className = 'approval-panel'; parent.append(root);
        const node = (tag, text, owner = root) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; owner.append(item); return item; };
        node('h3', 'Эскалации');
        const error = node('p', ''); error.setAttribute('role', 'status');
        const base = `/api/projects/${window.CURRENT_PROJECT_ID}/requirements/${requirement.id}/escalations`;
        async function request(suffix = '', method = 'GET', body) {
            const response = await TraceReqAuth.fetch(base + suffix, {method,
                ...(body ? {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {})});
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Ошибка эскалации');
            return data;
        }
        function action(title, run) {
            const button = node('button', title); button.type = 'button'; button.className = 'btn btn-secondary';
            button.onclick = async () => {
                button.disabled = true;
                try { await run(); } catch (e) { error.textContent = e.message; }
                finally { button.disabled = false; }
            };
            return button;
        }
        const status = await request('/status');
        if (status.active) {
            node('p', `Открыта эскалация #${status.active.id}: ${status.active.reason}. Инициатор: ${status.active.initiator_name}`);
            if (status.can_close) {
                const label = node('label', 'Обоснование завершения без изменения');
                const reason = node('textarea', undefined, label);
                node('p', 'Закрытие пометки не отменяет открытое согласование.');
                action('Завершить без изменения', async () => {
                    if (!reason.value.trim()) throw new Error('Укажите обоснование');
                    await request(`/${status.active.id}/close`, 'POST', {reason: reason.value});
                    await loadRequirements(); await viewRequirementDetail(requirement.id);
                });
            }
        } else node('p', 'Открытых эскалаций нет');
        if (status.can_open) {
            const label = node('label', 'Основание новой эскалации');
            const reason = node('textarea', undefined, label);
            action('Открыть эскалацию', async () => {
                if (!reason.value.trim()) throw new Error('Укажите основание');
                await request('', 'POST', {reason: reason.value});
                await loadRequirements(); await viewRequirementDetail(requirement.id);
            });
        }
        const history = node('div'); let cursor = null;
        const date = value => value ? new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z').toLocaleString() : '';
        async function load() {
            const items = await request(`?limit=50${cursor ? `&before_id=${cursor}` : ''}`);
            for (const item of items) {
                const article = node('article', undefined, history);
                node('p', `#${item.id} · ${item.initiator_name} · ${date(item.created_at)} · ${item.reason}`, article);
                if (item.state === 'closed') node('p', `${item.resolution === 'published' ? `Опубликована редакция #${item.published_revision_id}` : 'Завершено без изменения'} · ${item.closed_by_name} · ${date(item.closed_at)} · ${item.resolution_reason}`, article);
            }
            cursor = items.at(-1)?.id; more.hidden = items.length < 50;
        }
        const more = action('Ещё эскалации', load);
        await load();
    }
};
