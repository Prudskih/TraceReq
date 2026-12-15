'use strict';

(() => {
    const url = `/api/projects/${window.SETTINGS_PROJECT_ID}/git-settings`;
    const form = document.getElementById('gitSettingsForm');
    const status = document.getElementById('gitSettingsStatus');
    const list = document.getElementById('gitSettingsList');
    const name = document.getElementById('gitName');
    const address = document.getElementById('gitUrl');
    const useToken = document.getElementById('gitUseToken');
    const credentials = document.getElementById('gitCredentials');
    const username = document.getElementById('gitUsername');
    const token = document.getElementById('gitToken');
    const cancel = document.getElementById('gitCancel');
    const save = document.getElementById('gitSave');
    let editing = null;
    let busy = false;

    function syncCredentials() {
        credentials.hidden = !useToken.checked;
        username.disabled = !useToken.checked;
        token.disabled = !useToken.checked;
        if (!useToken.checked) token.value = '';
    }

    function reset() {
        editing = null;
        form.reset();
        syncCredentials();
        save.textContent = 'Добавить репозиторий';
        cancel.hidden = true;
    }

    async function request(path, options) {
        const response = await TraceReqAuth.fetch(path, options);
        if (response.status === 204) return;
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Не удалось обновить подключения Git.');
        return result;
    }

    function button(text, onClick) {
        const control = document.createElement('button');
        control.type = 'button';
        control.className = 'btn btn-secondary';
        control.textContent = text;
        control.onclick = onClick;
        return control;
    }

    async function refresh() {
        let repositories;
        try {
            repositories = await request(url);
        } catch (error) {
            list.replaceChildren();
            const item = document.createElement('li');
            item.append(button('Повторить загрузку подключений', () => {
                if (!busy) update(async () => { await refresh(); status.textContent = ''; });
            }));
            list.append(item);
            throw error;
        }
        list.replaceChildren();
        if (!repositories.length) {
            const empty = document.createElement('li');
            empty.textContent = 'Репозитории пока не подключены.';
            list.append(empty);
        }
        for (const repo of repositories) {
            const item = document.createElement('li');
            item.append(`${repo.name} · ${repo.url}${repo.has_token ? ' · Токен сохранён' : ''} `);
            item.append(button('Редактировать', () => {
                if (busy) return;
                editing = repo;
                name.value = repo.name;
                address.value = repo.url;
                username.value = repo.username;
                token.value = '';
                useToken.checked = repo.has_token;
                syncCredentials();
                save.textContent = 'Сохранить подключение';
                cancel.hidden = false;
                name.focus();
            }));
            item.append(button('Удалить', async () => {
                if (busy || !window.confirm(`Удалить подключение «${repo.name}»?`)) return;
                await update(async () => {
                    await request(`${url}/${repo.id}`, {method: 'DELETE'});
                    if (editing?.id === repo.id) reset();
                    await refresh();
                    status.textContent = 'Подключение удалено.';
                });
            }));
            list.append(item);
        }
    }

    async function update(operation) {
        busy = true;
        status.textContent = 'Обновление подключений Git…';
        save.disabled = true;
        try {
            await operation();
        } catch (error) {
            status.textContent = error.message;
        } finally {
            busy = false;
            save.disabled = false;
        }
    }

    useToken.onchange = syncCredentials;
    cancel.onclick = () => { if (!busy) reset(); };
    form.onsubmit = async event => {
        event.preventDefault();
        if (busy) return;
        const body = {
            name: name.value,
            url: address.value.trim(),
            username: useToken.checked ? username.value : '',
        };
        if (useToken.checked) {
            if (token.value.trim()) body.token = token.value;
            else if (!editing?.has_token || body.url !== editing.url) {
                status.textContent = 'Введите токен доступа для этого репозитория.';
                return;
            }
        } else if (editing?.has_token) {
            body.token = null;
        }
        await update(async () => {
            await request(editing === null ? url : `${url}/${editing.id}`, {
                method: editing === null ? 'POST' : 'PUT',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            });
            reset();
            await refresh();
            status.textContent = 'Подключение сохранено.';
        });
    };
    update(async () => {
        await refresh();
        status.textContent = '';
    });
})();
