'use strict';
(() => {
  const form = document.getElementById('jiraConnectForm');
  const status = document.getElementById('jiraConnectionStatus');
  const button = document.getElementById('jiraConnectButton');
  const site = document.getElementById('jiraSite');
  const key = document.getElementById('jiraProjectKey');
  const endpoint = `/api/projects/${window.SETTINGS_PROJECT_ID}/jira`;
  let submitting = false;
  async function request(path, options) {
    const response = await TraceReqAuth.fetch(endpoint + path, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Не удалось настроить Jira.');
    return data;
  }
  const retry = document.getElementById('jiraRetry');
  retry.onclick = load;
  function load() {
    retry.hidden = true;
    status.textContent = 'Проверка подключения Jira…';
    request('').then(data => {
      status.textContent = data.connected ? `Подключён проект ${data.project_key}: ${data.site_url}` : 'Jira не подключена.';
      if (!data.configured) status.textContent += ' Настройте JIRA_CLIENT_ID, JIRA_CLIENT_SECRET и JIRA_TOKEN_KEY на сервере.';
      if (!site.value) site.value = data.site_url || '';
      if (!key.value) key.value = data.project_key || '';
      button.textContent = data.connected ? 'Переподключить Jira' : 'Подключить Jira';
      button.disabled = !data.configured;
    }).catch(error => { status.textContent = error.message; retry.hidden = false; });
  }
  load();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submitting) return;
    submitting = true; button.disabled = true;
    status.textContent = 'Подготовка перехода в Jira…';
    try {
      const data = await request('/connect', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({site_url:site.value.trim(), project_key:key.value.trim()})});
      window.location.assign(data.authorization_url);
    } catch (error) {
      status.textContent = error.message;
      submitting = false; button.disabled = false;
    }
  });
})();
