'use strict';
(() => {
    const form = document.getElementById('analysisSettingsForm');
    if (!form) return;
    const status = document.getElementById('analysisSettingsStatus');
    const projectStatus = document.getElementById('analysisProjectStatus');
    const enabled = document.getElementById('analysisEnabled');
    const model = document.getElementById('analysisModel');
    const limit = document.getElementById('analysisLimit');
    const bytes = document.getElementById('analysisBytes');
    const glossary = document.getElementById('analysisGlossary');
    const button = document.getElementById('analysisSettingsSave');
    const controls = [enabled, model, limit, bytes, glossary, button];
    const connectionStatus = document.getElementById('openCodeConnectionStatus');
    const connectionButton = document.getElementById('checkOpenCodeConnection');
    const endpoint = `/api/projects/${window.SETTINGS_PROJECT_ID}/analysis-settings`;
    let saving = false;
    let loaded = false;
    function lock(value) { controls.forEach(item => { item.disabled = value; }); }

    function settings() {
        const groups = glossary.value.split(/\r?\n/).filter(line => line.trim())
            .map(line => line.split('=').map(term => term.trim()));
        if (groups.length > 100 || groups.some(group => group.length < 2 || group.length > 10 ||
                group.some(term => !term || term.length > 100))) {
            throw new Error('Проверьте глоссарий. Введите до 100 групп по 2–10 терминов длиной до 100 символов.');
        }
        return {
            enabled: enabled.checked, model: model.value.trim(), glossary: groups,
            context_limit: limit.value ? Number(limit.value) : null,
            context_max_bytes: bytes.value ? Number(bytes.value) : null,
        };
    }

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
        enabled.checked = data.enabled;
        model.value = data.model;
        limit.max = limit.placeholder = String(data.server_limit);
        bytes.max = bytes.placeholder = String(data.server_max_bytes);
        limit.value = data.context_limit ?? '';
        bytes.value = data.context_max_bytes ?? '';
        glossary.value = data.glossary.map(group => group.join(' = ')).join('\n');
        document.getElementById('analysisLimits').textContent =
            `Лимит других требований — ${data.server_limit}. Бюджет с учётом выбранной редакции — ${data.server_max_bytes} байт. Оставьте поля пустыми для серверных значений. Для проверки отчёта предусмотрен отдельный резерв.`;
    }

    const retry = document.getElementById('analysisSettingsRetry');
    retry.onclick = load;
    async function load() {
        retry.hidden = true;
        lock(true);
        status.textContent = '';
        projectStatus.textContent = 'Загрузка настроек анализа проекта…';
        try {
            const data = await request();
            showProjectStatus(data);
            loaded = true;
            lock(false);
        } catch (error) {
            projectStatus.textContent = 'Не удалось загрузить состояние анализа проекта.';
            status.textContent = error.message;
            retry.hidden = false;
        }
    }
    load();
    form.addEventListener('submit', async event => {
        event.preventDefault(); if (saving || !loaded) return;
        saving = true; lock(true);
        status.textContent = 'Сохранение настроек…';
        try {
            const data = await request({method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify(settings())});
            showProjectStatus(data);
            status.textContent = 'Настройки ИИ сохранены.';
        } catch (error) { status.textContent = error.message; }
        finally { saving = false; lock(false); }
    });
})();
