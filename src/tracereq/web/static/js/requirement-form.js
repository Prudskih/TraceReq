/* Формы сохраняют снимки через существующий API предложений. */
window.RequirementForm = (() => {
    const roles = {analyst:'Аналитик', lead_analyst:'Главный аналитик', product_owner:'Владелец продукта', external_stakeholder:'Внешний стейкхолдер', system_admin:'Системный администратор', legacy:'Роль не указана'};
    const canEdit = req => window.CURRENT_PROJECT_PERMISSIONS.includes('edit_requirement') ||
        (window.CURRENT_PROJECT_PERMISSIONS.includes('suggest_requirement') && req.creator_role === 'external_stakeholder' && req.author_user_id === window.CURRENT_USER_ID);
    function editReason(req, proposal, revision, rounds) {
        if (!canEdit(req)) return 'Недостаточно прав для редактирования требования.';
        if (!proposal || !revision) return 'Выберите предложение.';
        if (revision.id !== proposal.head_revision_id) return 'Для редактирования выберите последнюю редакцию предложения.';
        if (proposal.review_state === 'review_rejected') return 'Предложение отклонено аналитиком. Создайте новое предложение.';
        if (rounds.some(round => round.state === 'open' && round.proposal_id === proposal.id)) return 'Редакция зафиксирована до завершения согласования.';
        if (revision.id !== req.active_revision_id && revision.base_active_revision_id !== req.active_revision_id) return 'Действующая редакция изменилась. Создайте предложение от актуальной редакции.';
        return '';
    }
    const node = (tag, text, parent) => {
        const item = document.createElement(tag); if (text !== undefined) item.textContent = text; parent?.append(item); return item;
    };
    async function request(path, options) {
        const response = await TraceReqAuth.fetch(`/api/projects/${window.CURRENT_PROJECT_ID}${path}`, options);
        const data = await response.json();
        if (!response.ok) throw Object.assign(new Error(data.error || 'Не удалось сохранить редакцию.'), {status:response.status});
        return data;
    }
    async function mount(parent, {req, proposal, revision, draft, onSave, onCancel}) {
        const creating = !req;
        const [types, statuses, priorities, candidates, availableRoles] = await Promise.all([
            request('/catalogs/requirement_type'), request('/catalogs/status'), request('/catalogs/priority'), request('/source-candidates'),
            request(creating ? '/creation-roles' : `/requirements/${req.id}/editing-roles`),
        ]);
        const form = node('form', undefined, parent); form.className = 'trq-requirement-form';
        const field = (text, tag = 'input') => { const label = node('label', text, form); label.className = 'field'; return node(tag, undefined, label); };
        const title = field('Название *'); title.required = true; title.maxLength = 500;
        const description = field('Описание', 'textarea'); description.rows = 9;
        const type = field('Тип требования *', 'select'); type.required = true;
        const status = field('Статус', 'select'); const priority = field('Приоритет', 'select');
        const sourceSearch = field('Поиск участников-источников'); sourceSearch.type = 'search';
        const sources = field('Участники-источники', 'select'); sources.multiple = true; sources.size = 5;
        const legacy = node('p', '', form);
        const role = field(creating ? 'Роль создания *' : 'Роль редактора *', 'select'); role.required = true;
        const message = node('p', '', form); message.className = 'error-text'; message.setAttribute('role', 'alert');
        const footer = node('div', undefined, form); footer.className = 'trq-editor-footer';
        const saveButton = node('button', creating ? 'Создать требование' : 'Сохранить редакцию', footer); saveButton.className = 'btn btn-primary'; saveButton.type = 'submit'; saveButton.disabled = true;
        const cancel = node('button', 'Отмена', footer); cancel.type = 'button'; cancel.className = 'btn btn-secondary'; cancel.onclick = onCancel;
        const content = revision?.content;
        const conflict = node('a', 'Открыть последнюю редакцию в новой вкладке', form);
        conflict.hidden = true; conflict.target = '_blank'; conflict.rel = 'noopener';
        if (!creating) conflict.href = `/project/${window.CURRENT_PROJECT_ID}/requirements/${req.id}?version=${proposal.id}`;
        title.oninput = () => title.setCustomValidity('');
        for (const [select, entries, key, defaultCode] of [[type,types,'requirement_type',''], [status,statuses,'status','DRAFT'], [priority,priorities,'priority','MEDIUM']]) {
            if (select === type && creating) select.add(new Option('Выберите тип', ''));
            for (const item of entries) {
                if (!item.is_active && item.id !== content?.[`${key}_id`]) continue;
                select.add(new Option(item.name + (item.is_active ? '' : ' (отключено)'), item.id));
            }
            const initialType = document.getElementById('filterType')?.value || '';
            select.value = String(content?.[`${key}_id`] ?? (key === 'requirement_type' ? initialType : entries.find(item => item.is_active && item.code === defaultCode)?.id) ?? '');
        }
        const selected = new Set((content?.sources || []).map(item => item.user_id));
        const people = new Map(candidates.map(item => [item.user_id, item]));
        (content?.sources || []).forEach(item => people.set(item.user_id, item));
        people.forEach(item => sources.add(new Option(item.username, item.user_id, false, selected.has(item.user_id))));
        sourceSearch.oninput = () => { for (const option of sources.options) option.hidden = !option.selected && !option.text.toLocaleLowerCase().includes(sourceSearch.value.toLocaleLowerCase()); };
        if (availableRoles.length > 1) role.add(new Option('Выберите роль', ''));
        availableRoles.forEach(value => role.add(new Option(roles[value] || value, value)));
        title.value = content?.title || ''; description.value = content?.description || '';
        legacy.textContent = content?.legacy_source ? `Прежний источник: ${content.legacy_source}. Выбор участников заменит его.` : '';
        const values = () => ({title:title.value, description:description.value, requirement_type_id:type.value, status_id:status.value, priority_id:priority.value, source_user_ids:[...sources.selectedOptions].map(item => Number(item.value)), role:role.value});
        let baseline = JSON.stringify(values()), saving = false;
        if (draft) {
            title.value = draft.title; description.value = draft.description; type.value = draft.requirement_type_id; status.value = draft.status_id; priority.value = draft.priority_id; role.value = draft.role;
            for (const option of sources.options) option.selected = draft.source_user_ids.includes(Number(option.value));
        }
        async function save() {
            if (!title.value.trim()) {
                message.textContent = 'Введите название требования.';
                title.setCustomValidity(message.textContent); title.reportValidity(); title.focus();
                return false;
            }
            if (saving || !form.reportValidity()) return false;
            conflict.hidden = true;
            saveButton.textContent = 'Сохранение…';
            saving = true; message.textContent = ''; form.querySelectorAll('input, textarea, select, button').forEach(item => { item.disabled = true; });
            try {
                const value = values();
                const data = {...value, requirement_type_id:Number(value.requirement_type_id), status_id:Number(value.status_id), priority_id:Number(value.priority_id)}; delete data.role;
                if (creating) data.creator_role = value.role;
                else {
                    data.editor_role = value.role; data.expected_revision_id = revision.id;
                    if (content.legacy_source && !data.source_user_ids.length) delete data.source_user_ids;
                }
                const result = await request(creating ? '/requirements' : `/requirements/${req.id}/proposals/${proposal.id}`, {method:creating?'POST':'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
                baseline = JSON.stringify(values());
                await onSave(result); return true;
            } catch (error) {
                conflict.hidden = creating || error.status !== 409;
                message.textContent = error.message + (conflict.hidden ? '' : ' Ввод сохранён в этой форме. Сверьте изменения и перенесите их в актуальную редакцию.');
                if (!conflict.hidden) conflict.focus();
                return false;
            } finally {
                saving = false;
                saveButton.textContent = creating ? 'Создать требование' : 'Сохранить редакцию';
                form.querySelectorAll('input, textarea, select, button').forEach(item => { item.disabled = false; });
            }
        }
        form.onsubmit = event => { event.preventDefault(); save(); };
        saveButton.disabled = false; title.focus();
        return {isDirty:() => JSON.stringify(values()) !== baseline, isSaving:() => saving, save, values};
    }
    return {mount, canEdit, editReason, roles};
})();
