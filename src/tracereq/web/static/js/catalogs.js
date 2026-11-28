(() => {
    'use strict';
    const root = document.getElementById('catalogs');
    const error = document.getElementById('catalogError');
    const kinds = [['requirement_type', 'Типы требований'], ['status', 'Статусы'], ['priority', 'Приоритеты'], ['link_type', 'Типы связей']];
    let kind = 'requirement_type', entries = [], editing = null, baseline = '', generation = 0, saving = false;
    function node(tag, text, parent, className) {
        const el = document.createElement(tag);
        if (text !== undefined) el.textContent = text;
        if (className) el.className = className;
        parent?.append(el);
        return el;
    }
    function button(text, parent, action, primary = false) {
        const el = node('button', text, parent, primary ? 'btn btn-primary' : 'btn btn-secondary');
        el.type = 'button'; el.onclick = action; return el;
    }
    async function request(method = 'GET', body, id) {
        const response = await TraceReqAuth.fetch(`/api/projects/${window.CATALOG_PROJECT_ID}/catalogs/${kind}${id ? '/' + id : ''}`, {
            method, headers: {'Content-Type': 'application/json'}, ...(body ? {body: JSON.stringify(body)} : {}),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Не удалось выполнить действие.');
        return data;
    }
    const tabs = node('div', undefined, root, 'trq-catalog-tabs');
    tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Справочники проекта');
    const toolbar = node('div', undefined, root, 'trq-catalog-toolbar');
    const heading = node('h2', '', toolbar);
    const add = button('Добавить', toolbar, () => edit(null));
    const editor = node('section', undefined, root, 'trq-catalog-editor'); editor.hidden = true;
    const editorTitle = node('h3', '', editor);
    const form = node('form', undefined, editor);
    const nameLabel = node('label', 'Название *', form, 'field');
    const name = node('input', undefined, nameLabel); name.required = true; name.maxLength = 200;
    const shortLabel = node('label', 'Короткое обозначение *', form, 'field');
    const short = node('input', undefined, shortLabel); short.required = true;
    const colorLabel = node('label', 'Цвет', form, 'field');
    const color = node('input', undefined, colorLabel); color.type = 'color';
    const direction = node('p', '', form, 'trq-catalog-direction');
    const formError = node('p', '', form, 'error-text'); formError.setAttribute('role', 'alert'); formError.hidden = true;
    const actions = node('div', undefined, form, 'trq-form-actions');
    const save = node('button', 'Сохранить', actions, 'btn btn-primary'); save.type = 'submit';
    const cancel = button('Отмена', actions, () => { if (canLeave()) editor.hidden = true; });
    const listing = node('div', undefined, root);
    const snapshot = () => JSON.stringify({name: name.value, short: short.value, color: color.value});
    function setSaving(value) {
        saving = value;
        root.querySelectorAll('button, input').forEach(control => { control.disabled = value; });
    }
    function canLeave() { return !saving && (editor.hidden || snapshot() === baseline || window.confirm('Отбросить несохранённые изменения?')); }
    kinds.forEach(([id, label]) => {
        const tab = button(label, tabs, () => { if (!canLeave()) return; kind = id; editor.hidden = true; load(); });
        tab.dataset.kind = id; tab.setAttribute('role', 'tab'); tab.id = `catalog-tab-${id}`;
        tab.setAttribute('aria-controls', 'catalogTable');
    });
    listing.id = 'catalogTable'; listing.setAttribute('role', 'tabpanel');
    function edit(item) {
        if (!canLeave()) return;
        editing = item; editor.hidden = false; formError.hidden = true;
        editorTitle.textContent = item ? 'Редактировать значение' : 'Добавить значение';
        name.value = item?.name || ''; short.value = item?.short_label || ''; color.value = item?.color || '#526f8a';
        const typed = kind === 'requirement_type' || kind === 'link_type';
        shortLabel.hidden = !typed; short.required = typed; short.maxLength = kind === 'link_type' ? 3 : 12;
        colorLabel.hidden = kind !== 'requirement_type';
        direction.hidden = kind !== 'link_type'; direction.textContent = item?.is_symmetric ? '↔ Симметричная связь' : '→ Направленная связь';
        baseline = snapshot(); name.focus();
    }
    function render() {
        listing.replaceChildren();
        const table = node('table', undefined, listing, 'trq-table'); table.setAttribute('aria-label', kinds.find(x => x[0] === kind)[1]);
        const head = node('tr', undefined, node('thead', undefined, table));
        const typed = kind === 'requirement_type' || kind === 'link_type';
        const labels = ['Название', ...(typed ? ['Обозначение'] : []), ...(kind === 'link_type' ? ['Направление'] : []), 'Состояние', 'Действия'];
        labels.forEach(label => node('th', label, head));
        const body = node('tbody', undefined, table);
        entries.forEach(item => {
            const row = node('tr', undefined, body); row.classList.toggle('trq-inactive', !item.is_active);
            node('td', item.name, row);
            if (typed) {
                const badge = node('span', item.short_label || '—', node('td', undefined, row), 'trq-type-badge');
                if (/^#[0-9a-f]{6}$/i.test(item.color || '')) badge.style.setProperty('--type-color', item.color);
            }
            if (kind === 'link_type') node('td', item.is_symmetric ? '↔ Симметричная' : '→ Направленная', row);
            node('td', item.is_active ? 'Включено' : 'Отключено', row);
            const actions = node('div', undefined, node('td', undefined, row), 'trq-row-actions');
            button('Редактировать', actions, () => edit(item));
            const toggle = button(item.is_active ? 'Отключить' : 'Включить', actions, async () => {
                if (!canLeave()) return;
                setSaving(true);
                try { await request('PUT', {is_active: !item.is_active}, item.id); editor.hidden = true; await load(); }
                catch (failure) { error.textContent = failure.message; }
                finally { setSaving(false); }
            });
        });
        if (!entries.length) node('p', 'Значений нет. Добавьте первое значение.', listing, 'trq-list-status');
    }
    async function load() {
        const version = ++generation; error.textContent = '';
        heading.textContent = kinds.find(x => x[0] === kind)[1];
        tabs.querySelectorAll('button').forEach(tab => tab.setAttribute('aria-selected', String(tab.dataset.kind === kind)));
        listing.setAttribute('aria-labelledby', `catalog-tab-${kind}`);
        listing.replaceChildren(node('p', 'Загрузка справочника…', undefined, 'trq-list-status'));
        try { const data = await request(); if (version !== generation) return; entries = data; render(); }
        catch (failure) { if (version === generation) error.textContent = failure.message; }
    }
    form.addEventListener('input', () => { formError.hidden = true; });
    form.addEventListener('submit', async event => {
        event.preventDefault(); if (saving) return;
        const data = {name: name.value.trim()};
        if (!shortLabel.hidden) data.short_label = short.value.trim();
        if (!colorLabel.hidden) data.color = color.value;
        if (!data.name || (!shortLabel.hidden && !data.short_label)) { formError.textContent = 'Заполните обязательные поля.'; formError.hidden = false; return; }
        setSaving(true);
        try { await request(editing ? 'PUT' : 'POST', data, editing?.id); editor.hidden = true; await load(); }
        catch (failure) { formError.textContent = failure.message; formError.hidden = false; }
        finally { setSaving(false); }
    });
    TraceReqAuth.protectDraft(() => !editor.hidden && snapshot() !== baseline, () => saving);
    load();
})();
