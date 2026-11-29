'use strict';
(() => {
    const form = document.getElementById('analysisSettingsForm');
    if (!form) return;
    const status = document.getElementById('analysisSettingsStatus');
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
            connectionStatus.textContent = 'Сервер OpenCode доступен. Вход в ChatGPT и доступную модель можно проверить в OpenCode.';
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
    request().then(data => { enabled.checked = data.enabled; model.value = data.model; button.disabled = false; status.textContent = ''; }).catch(error => { status.textContent = error.message; });
    form.addEventListener('submit', async event => {
        event.preventDefault(); if (saving) return;
        saving = true; button.disabled = true;
        try {
            await request({method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({enabled:enabled.checked, model:model.value.trim()})});
            status.textContent = 'Настройки ИИ сохранены.';
        } catch (error) { status.textContent = error.message; }
        finally { saving = false; button.disabled = false; }
    });
})();
