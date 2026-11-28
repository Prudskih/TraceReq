'use strict';

(() => {
  const membersPage = Boolean(document.getElementById('membersList'));
  const container = document.getElementById(membersPage ? 'membersList' : 'usersList');
  const search = document.getElementById('accessSearch');
  const error = document.getElementById('accessError');
  const dialog = document.getElementById('accessDialog');
  const retry = document.getElementById('accessRetry');
  const prefix = `/api/projects/${window.ACCESS_PROJECT_ID}`;
  const roles = window.PROJECT_ROLE_OPTIONS || [];
  let records = [], candidates = [], page = 0, busy = false, dirty = () => false;
  let opener;
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, action, cls = 'btn btn-secondary') => {
    const node = el('button', text, cls);
    node.type = 'button';
    node.addEventListener('click', action);
    return node;
  };
  async function request(path, method = 'GET', body) {
    const response = await TraceReqAuth.fetch(path, {method,
      ...(body === undefined ? {} : {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})});
    let data;
    try { data = await response.json(); } catch { throw new Error('Не удалось прочитать ответ сервера. Повторите загрузку.'); }
    if (!response.ok) throw new Error(data.error || 'Не удалось выполнить действие');
    return data;
  }
  const userOf = record => record.user || record;
  const matches = (user, query) => `${user.display_name || ''} ${user.username}`.toLocaleLowerCase().includes(query.toLocaleLowerCase().trim());
  const roleLabels = values => values.map(value => roles.find(role => role.value === value)?.label || value).join(', ') || 'Прочий участник команды';
  function close() {
    if (busy || (dirty() && !window.confirm('Отбросить несохранённые изменения?'))) return;
    dirty = () => false;
    dialog.close();
    if (opener?.isConnected) opener.focus();
  }
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  TraceReqAuth.protectDraft(() => dirty(), () => busy);
  function start(title) {
    opener = document.activeElement;
    dialog.replaceChildren(el('h2', title));
    dialog.firstChild.id = 'accessDialogTitle';
    dirty = () => false;
    dialog.showModal();
  }
  function formFooter(form, label, save) {
    const failure = el('p'); failure.setAttribute('role', 'alert');
    const footer = el('div', undefined, 'trq-toolbar');
    const submit = el('button', label, 'btn btn-primary'); submit.type = 'submit';
    footer.append(submit, button('Отмена', close)); form.append(failure, footer);
    form.addEventListener('submit', async event => {
      event.preventDefault(); if (busy || !form.reportValidity()) return;
      busy = true; failure.textContent = '';
      const controls = [...form.querySelectorAll('input, select, button')];
      const disabled = controls.map(node => node.disabled);
      controls.forEach(node => { node.disabled = true; });
      try {
        const destination = await save();
        dirty = () => false; dialog.close();
        if (typeof destination === 'string') {
          busy = false;
          window.location.assign(destination);
          return;
        }
        await load();
        search.focus();
      } catch (problem) { failure.textContent = problem.message; }
      finally { busy = false; controls.forEach((node, i) => { node.disabled = disabled[i]; }); }
    });
  }
  function roleFields(form, selected = []) {
    const fieldset = el('fieldset', undefined, 'trq-access-roles');
    fieldset.append(el('legend', 'Роли в проекте'));
    const inputs = roles.map(role => {
      const label = el('label'); const input = el('input');
      input.type = 'checkbox'; input.value = role.value; input.checked = selected.includes(role.value);
      label.append(input, document.createTextNode(` ${role.label}`)); fieldset.append(label); return input;
    });
    form.append(fieldset);
    return () => inputs.filter(input => input.checked).map(input => input.value);
  }
  function editRoles(member) {
    start(`Роли: ${member.user.username}`);
    const form = el('form'); dialog.append(form);
    const selected = roleFields(form, member.roles);
    dirty = () => JSON.stringify([...selected()].sort()) !== JSON.stringify([...member.roles].sort());
    formFooter(form, 'Сохранить', async () => {
      await request(`${prefix}/members/${member.user.id}/roles`, 'PUT', {roles: selected()});
      if (member.user.id === Number(document.body.dataset.currentUser)) return window.location.pathname;
    });
  }
  function remove(member) {
    start('Исключить из проекта');
    const identity = member.user.display_name ? `${member.user.display_name} (${member.user.username})` : member.user.username;
    dialog.append(el('p', `Исключить участника «${identity}»? Авторство и история сохранятся.`));
    const form = el('form'); dialog.append(form);
    formFooter(form, 'Исключить из проекта', async () => {
      await request(`${prefix}/members/${member.user.id}`, 'DELETE');
      if (!window.CAN_ASSIGN_ROLES && member.user.id === Number(document.body.dataset.currentUser)) return '/';
    });
  }
  function add() {
    start('Добавить участника');
    const form = el('form'); dialog.append(form);
    const label = el('label', 'Поиск пользователя', 'field');
    const input = el('input'); input.type = 'search'; input.placeholder = 'Имя или логин'; label.append(input);
    const selectLabel = el('label', 'Пользователь', 'field');
    const select = el('select'); select.required = true; selectLabel.append(select);
    const available = candidates.filter(user => !records.some(member => member.user.id === user.id));
    function options() {
      select.replaceChildren();
      const matchesSearch = available.filter(user => matches(user, input.value));
      const placeholder = el('option', matchesSearch.length ? 'Выберите пользователя' : 'Нет доступных пользователей'); placeholder.value = ''; select.append(placeholder);
      for (const user of matchesSearch.slice(0, 50)) {
        const option = el('option', user.display_name ? `${user.display_name} (${user.username})` : user.username);
        option.value = String(user.id); select.append(option);
      }
    }
    input.addEventListener('input', options); options();
    form.append(label, selectLabel, el('p', 'Показаны первые 50 совпадений. Пользователи доступны после первого входа в TraceReq.'));
    const selected = window.CAN_ASSIGN_ROLES ? roleFields(form) : () => [];
    if (!window.CAN_ASSIGN_ROLES) form.append(el('p', 'Участник будет добавлен без проектных ролей. Роли назначает системный администратор.'));
    dirty = () => Boolean(select.value || selected().length);
    formFooter(form, 'Добавить', () => request(`${prefix}/members`, 'POST', {
      user_id: Number(select.value), ...(window.CAN_ASSIGN_ROLES ? {roles: selected()} : {})
    }));
    input.focus();
  }
  function editGrant(user) {
    start(`Создание проектов: ${user.username}`);
    const form = el('form'); dialog.append(form);
    const label = el('label'); const input = el('input'); input.type = 'checkbox'; input.checked = user.can_create_projects;
    label.append(input, document.createTextNode(' Разрешить создавать проекты')); form.append(label);
    dirty = () => input.checked !== user.can_create_projects;
    formFooter(form, 'Сохранить', () => request(`/api/users/${user.id}/project-creation`, 'PUT', {allowed: input.checked}));
  }
  function render() {
    const filtered = records.filter(record => matches(userOf(record), search.value));
    page = Math.min(page, Math.max(0, Math.ceil(filtered.length / 25) - 1));
    const table = el('table', undefined, 'trq-table trq-access-table');
    const head = el('thead'); const heading = el('tr');
    for (const name of ['Имя', 'Логин', membersPage ? 'Роли в проекте' : 'Право создания проектов', 'Действия']) heading.append(el('th', name));
    head.append(heading); table.append(head); const body = el('tbody');
    for (const record of filtered.slice(page * 25, (page + 1) * 25)) {
      const user = userOf(record); const row = el('tr');
      row.append(el('td', user.display_name || 'Не указано'), el('td', user.username),
        el('td', membersPage ? roleLabels(record.roles) : (user.can_create_projects ? 'Выдано' : 'Не выдано')));
      const actions = el('td'); const group = el('div', undefined, 'trq-row-actions');
      if (membersPage) {
        if (window.CAN_ASSIGN_ROLES) group.append(button('Изменить роли', () => editRoles(record)));
        group.append(button('Исключить из проекта', () => remove(record), 'btn btn-danger'));
      } else group.append(button('Изменить', () => editGrant(user)));
      actions.append(group); row.append(actions); body.append(row);
    }
    table.append(body); container.replaceChildren(table);
    if (!filtered.length) container.append(el('p', search.value ? 'Ничего не найдено' : (membersPage ? 'Участников пока нет' : 'Пользователей пока нет')));
    const paging = document.getElementById('accessPaging');
    const previous = button('Назад', () => { page--; render(); }); previous.disabled = page === 0;
    const next = button('Далее', () => { page++; render(); }); next.disabled = (page + 1) * 25 >= filtered.length;
    paging.replaceChildren(el('span', `Найдено: ${filtered.length} · Страница ${page + 1} из ${Math.max(1, Math.ceil(filtered.length / 25))}`), previous, next);
  }
  async function load() {
    error.textContent = ''; retry.hidden = true;
    try {
      if (membersPage) [records, candidates] = await Promise.all([request(`${prefix}/members`), request(`${prefix}/member-candidates`)]);
      else records = await request('/api/users');
      search.disabled = false; render();
      if (membersPage) document.getElementById('addMember').disabled = false;
    } catch (failure) { error.textContent = failure.message; retry.hidden = false; }
  }
  search.addEventListener('input', () => { page = 0; render(); });
  retry.addEventListener('click', load);
  document.getElementById('addMember')?.addEventListener('click', add);
  load();
})();
