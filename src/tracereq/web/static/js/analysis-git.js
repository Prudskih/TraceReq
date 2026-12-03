'use strict';

window.AnalysisGit = (() => {
    const states = {
        not_connected: 'Git не подключён. Код не учитывался.',
        skipped: 'Выбран анализ без кода.',
        used: 'В анализ вошли отобранные фрагменты кода.',
        unavailable: 'Git недоступен. Код не учитывался.',
        no_match: 'Связанные фрагменты кода не найдены в просмотренной выборке.',
        budget_excluded: 'Отобранные фрагменты кода не поместились в запрос к модели.',
    };
    const kinds = {
        implementation_conflict: 'Возможное противоречие реализации',
        component_change: 'Возможное изменение компонента',
    };

    function node(tag, text, host) {
        const element = document.createElement(tag);
        if (text !== undefined) element.textContent = text;
        host.append(element);
        return element;
    }

    function mount(host, projectId) {
        const controller = new AbortController();
        const url = `/api/projects/${projectId}/analysis-git`;
        const options = new Map();
        const details = node('details', undefined, host);
        node('summary', 'Репозитории и ветки Git', details);
        const status = node('p', '', details);
        status.setAttribute('role', 'status');
        const list = node('div', undefined, details);
        let loaded = false;
        let loading = false;

        async function read(path) {
            const response = await TraceReqAuth.fetch(path, {signal: controller.signal});
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || 'Не удалось прочитать данные Git.');
            return result;
        }

        function addOption(select, value, label) {
            const option = document.createElement('option');
            option.textContent = label;
            option.value = value;
            select.add(option);
        }

        function addRepository(repo) {
            const entry = node('div', undefined, list);
            const label = node('label', repo.name + ' ', entry);
            const select = node('select', undefined, label);
            addOption(select, '', 'Ветка по умолчанию');
            addOption(select, 'skip', 'Исключить репозиторий');
            select.value = '';
            options.set(repo.id, select);
            const load = node('button', 'Загрузить ветки', entry);
            load.type = 'button';
            load.className = 'btn btn-secondary';
            const note = node('p', '', entry);
            note.setAttribute('role', 'status');
            load.onclick = async () => {
                if (load.disabled) return;
                load.disabled = true;
                note.textContent = 'Загрузка веток…';
                try {
                    const refs = await read(`${url}/${repo.id}/branches`);
                    if (controller.signal.aborted) return;
                    for (const branch of refs.branches) {
                        addOption(select, 'branch:' + branch,
                            branch === refs.default_branch ? `${branch} (по умолчанию)` : branch);
                    }
                    load.hidden = true;
                    note.textContent = refs.branches.length ? '' : 'Ветки отсутствуют.';
                } catch (error) {
                    if (!controller.signal.aborted) note.textContent = error.message;
                } finally {
                    load.disabled = false;
                }
            };
        }

        details.ontoggle = async () => {
            if (!details.open || loading || loaded) return;
            loading = true;
            status.textContent = 'Загрузка репозиториев…';
            try {
                const repositories = await read(url);
                if (controller.signal.aborted) return;
                repositories.forEach(addRepository);
                loaded = true;
                status.textContent = repositories.length ? '' : 'Git не подключён.';
            } catch (error) {
                if (!controller.signal.aborted) status.textContent = error.message;
            } finally {
                loading = false;
            }
        };

        return {
            requestOptions() {
                if (!loaded) return {};
                const git_branches = [];
                for (const [repository_id, select] of options) {
                    if (select.value === 'skip') continue;
                    const branch = select.value ? select.value.slice('branch:'.length) : null;
                    git_branches.push({repository_id, branch});
                }
                return {
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({git_branches}),
                };
            },
            dispose() { controller.abort(); },
        };
    }

    function render(report, host) {
        if (!report.git) return;
        node('h4', 'Риски по реализации', host);
        node('p', states[report.git.status], host);
        if (report.git.repositories.length) {
            const list = node('ul', undefined, host);
            for (const repo of report.git.repositories) {
                const name = repo.branch ? `${repo.name} · ${repo.branch}` : repo.name;
                const coverage = repo.fragment_count ? `Фрагментов: ${repo.fragment_count}` : states[repo.status];
                node('li', `${name} — ${coverage}`, list);
            }
        }
        if (report.git.status === 'used' && !report.code_risks.length) {
            node('p', 'В переданных фрагментах риски по реализации не выявлены.', host);
        }
        for (const risk of report.code_risks) {
            node('h5', kinds[risk.kind], host);
            node('p', risk.explanation, host);
        }
    }

    return {mount, render};
})();
