/* Сведения Jira читаются при открытии карточки; старые статусы не подставляются. */
window.JiraTasks = (() => {
  const endpoint = id => `/api/projects/${window.CURRENT_PROJECT_ID}/requirements/${id}/jira`;
  const node = (tag, text, parent) => { const item = document.createElement(tag); if (text !== undefined) item.textContent = text; parent?.append(item); return item; };
  async function request(id, options, suffix = '') {
    const response = await TraceReqAuth.fetch(endpoint(id) + suffix, options);
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw new Error(data?.error || 'Не удалось получить данные Jira.');
    return data;
  }
  const load = id => request(id).catch(error => ({error:error.message}));
  async function mount(parent, req, initial, onChanged = () => {}) {
    parent = node('section', undefined, parent);
    let data = initial ? await initial : await load(req.id), busy = false;
    const canManage = window.CURRENT_PROJECT_PERMISSIONS.includes('manage_links');
    function draw() {
      parent.replaceChildren();
      const error = node('p', data.error || '', parent); error.setAttribute('role','status');
      if (!data.error && !data.connected) node('p', 'Администратор ещё не подключил Jira к проекту.', parent);
      for (const issue of data.issues || []) {
        const row = node('article', undefined, parent); row.className = 'trq-relation-item';
        const link = node('a', issue.key, row); link.href = issue.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
        if (issue.available) node('span', ` ${issue.summary} · ${issue.status}`, row);
        else node('span', ' Статус: Недоступен', row);
        if (canManage) {
          const remove = node('button','Отвязать',row); remove.type = 'button'; remove.className = 'btn btn-secondary';
          remove.onclick = () => mutate(() => request(req.id, {method:'DELETE'}, '/' + encodeURIComponent(issue.id)));
        }
      }
      if (data.connected && !(data.issues || []).length) node('p','Привязанных задач нет.',parent);
      const refresh = node('button','Обновить статусы',parent); refresh.type='button'; refresh.className='btn btn-secondary';
      refresh.onclick = () => mutate(async () => {});
      if (canManage && data.connected) {
        const form = node('form',undefined,parent); form.className='access-form';
        const label = node('label','Ключ задачи Jira ',form); const input = node('input',undefined,label); input.required=true; input.maxLength=100; input.pattern='[A-Z][A-Z0-9_]*-[0-9]+'; input.placeholder='SCRUM-1';
        const submit = node('button','Привязать задачу',form); submit.type='submit'; submit.className='btn btn-primary';
        form.onsubmit = event => { event.preventDefault(); return mutate(() => request(req.id, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({issue_key:input.value.trim()})})); };
      }
      async function mutate(operation) {
        if (busy) return;
        busy=true; parent.querySelectorAll('button,input').forEach(item => {item.disabled=true;});
        try { await operation(); data=await load(req.id); onChanged(data); draw(); }
        catch (failure) {error.textContent=failure.message; parent.querySelectorAll('button,input').forEach(item => {item.disabled=false;});}
        finally {busy=false;}
      }
    }
    draw();
  }
  return {load,mount};
})();
