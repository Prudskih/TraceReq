'use strict';
(() => {
    const form = document.getElementById('analysisSettingsForm');
    if (!form) return;
    const status = document.getElementById('analysisSettingsStatus');
    const projectStatus = document.getElementById('analysisProjectStatus');
    const enabled = document.getElementById('analysisEnabled');
    const model = document.getElementById('analysisModel');
    const button = document.getElementById('analysisSettingsSave');
    const connectionStatus = document.getElementById('openCodeConnectionStatus');
    const connectionButton = document.getElementById('checkOpenCodeConnection');
    const endpoint = `/api/projects/${window.SETTINGS_PROJECT_ID}/analysis-settings`;
    let saving = false;

    connectionButton.addEventListener('click', async () => {
        connectionButton.disabled = true;
        connectionStatus.textContent = 'Проверка подключения…';
        try {
            const response = await TraceReqAuth.fetch(`${endpoint}/connection`);
            const data = await response.json();
            if (!response.ok || !data.available) {
                throw new Error(data.error || 'Не удалось проверить подключение к OpenCode.');
            }
            connectionStatus.textContent = `Сервер OpenCode доступен. Модель ${data.model} есть в списке сервера.`;
        } catch (error) {
            connectionStatus.textContent = error.message;
        } finally {
            connectionButton.disabled = false;
        }
    });

    async function request(options) {
        const response = await TraceReqAuth.fetch(endpoint, options);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Не удалось сохранить настройки ИИ.');
        return data;
    }
    function showProjectStatus(data) {
        projectStatus.textContent = data.enabled ? 'Ручной анализ в проекте включён.' : 'Ручной анализ в проекте отключён.';
    }

    const retry = document.getElementById('analysisSettingsRetry');
    retry.onclick = load;
    async function load() {
        retry.hidden = true;
        status.textContent = '';
        projectStatus.textContent = 'Загрузка настроек анализа проекта…';
        try {
            const data = await request();
            enabled.checked = data.enabled;
            model.value = data.model;
            button.disabled = false;
            showProjectStatus(data);
        } catch (error) {
            projectStatus.textContent = 'Не удалось загрузить состояние анализа проекта.';
            status.textContent = error.message;
            retry.hidden = false;
        }
    }
    load();
    form.addEventListener('submit', async event => {
        event.preventDefault(); if (saving) return;
        saving = true; button.disabled = true;
        try {
            const data = await request({method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:enabled.checked, model:model.value.trim()})});
            showProjectStatus(data);
            status.textContent = 'Настройки ИИ сохранены.';
        } catch (error) { status.textContent = error.message; }
        finally { saving = false; button.disabled = false; }
    });
})();
