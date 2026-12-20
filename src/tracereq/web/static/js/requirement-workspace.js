/* Одна карточка данных и действий для списка и полной страницы. */
window.RequirementWorkspace = (() => {
    const full = !!window.FULL_REQUIREMENT_PAGE;
    const states = {draft:'Черновик', analyst_review:'Рассмотрение аналитиком', reviewed:'Рассмотрено аналитиком', review_rejected:'Отклонено аналитиком', in_approval:'На согласовании', approved:'Утверждено', returned:'На доработке', rejected:'Отклонено', change_review:'Рассмотрение изменения', change_escalated:'Повторное согласование'};
    const widthKey = `tracereq:card-width:${window.CURRENT_USER_ID}`;
    const draftKey = `tracereq:draft:${window.CURRENT_USER_ID}:${window.CURRENT_PROJECT_ID}`;
    let trail = [];
    let current = null, form = null, linkForm = null, pendingForm = false, transferring = false, leaving = null, approvedLogout = false;
    const root = () => document.getElementById('requirementWorkspace');
    const node = (tag, text, parent, cls) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (cls) el.className = cls; parent?.append(el); return el; };
    const date = value => value ? new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z').toLocaleString('ru-RU') : 'дата не указана';
    const base = id => `/requirements/${id}`;
    async function request(path, options) {
        const response = await TraceReqAuth.fetch(`/api/projects/${window.CURRENT_PROJECT_ID}${path}`, options);
        const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Не удалось загрузить данные требования.'); return data;
    }
    function action(text, parent, run, primary = false) {
        const button = node('button', text, parent, primary ? 'btn btn-primary' : 'btn btn-secondary'); button.type = 'button';
        button.onclick = async () => {
            if (button.getAttribute('aria-busy') === 'true') return;
            button.setAttribute('aria-busy', 'true');
            try { await run(); } catch (error) { const message = current?.error; if (message) message.textContent = error.message; }
            finally { button.removeAttribute('aria-busy'); }
        };
        return button;
    }
    function rememberWidth(width) { try { localStorage.setItem(widthKey, String(width)); } catch (_) {} }
    function fitHeight() {
        if (!full && current) root().style.setProperty('--card-height', `${Math.max(300, window.innerHeight - Math.max(72, root().getBoundingClientRect().top) - 16)}px`);
    }
    function maxCardWidth() {
        // Оставляем списку 440 px и промежуток до карточки.
        return Math.max(360, document.getElementById('requirementLayout').clientWidth - 440 - 16);
    }
    function resize(width) {
        const layout = document.getElementById('requirementLayout');
        const max = maxCardWidth();
        const value = Math.min(Math.max(360, width), max);
        layout.style.setProperty('--detail-width', `${value}px`);
        const handle = root().querySelector('.trq-card-resize');
        handle?.setAttribute('aria-valuemax', String(max));
        handle?.setAttribute('aria-valuenow', String(Math.round(value)));
        return value;
    }
    function show() {
        root().hidden = false;
        document.getElementById('requirementLayout').classList.add('has-requirement');
        let width = 480; try { width = Number(localStorage.getItem(widthKey)) || width; } catch (_) {}
        if (!full) { resize(width); fitHeight(); }
    }
    function dirty() { return !!(form || linkForm)?.isDirty(); }
    async function canLeave() {
        if (pendingForm || (form || linkForm)?.isSaving()) return false;
        if (!dirty()) return true;
        if (leaving) return leaving;
        const editor = form || linkForm;
        leaving = new Promise(resolve => {
            const dialog = node('dialog', undefined, document.body, 'trq-unsaved-dialog');
            dialog.setAttribute('aria-label', 'Несохранённые изменения');
            node('h2', 'Несохранённые изменения', dialog);
            node('p', 'Сохранить изменения перед переходом?', dialog);
            const buttons = node('div', undefined, dialog, 'trq-form-actions');
            const finish = value => { dialog.close(); dialog.remove(); leaving = null; resolve(value); };
            action('Сохранить', buttons, async () => { buttons.querySelectorAll('button').forEach(button => { button.disabled = true; }); finish(await editor.save()); }, true);
            action('Отбросить', buttons, () => { linkForm?.discard(); linkForm = null; form = null; finish(true); });
            action('Продолжить редактирование', buttons, () => finish(false));
            dialog.addEventListener('cancel', event => { event.preventDefault(); if (!(form || linkForm)?.isSaving()) finish(false); });
            dialog.showModal();
        });
        return leaving;
    }
    async function close() {
        if (!await canLeave()) return;
        if (full) { window.location.assign(`/project/${window.CURRENT_PROJECT_ID}`); return; }
        const id = current?.id;
        current?.analysisDispose?.();
        current = null; form = null; linkForm = null; trail = []; root().replaceChildren(); root().hidden = true;
        if (typeof selectedRequirementId !== 'undefined') selectedRequirementId = null;
        document.getElementById('requirementLayout').classList.remove('has-requirement');
        document.querySelectorAll('.trq-requirements-table tr.selected').forEach(row => row.classList.remove('selected'));
        if (id) focusRequirementRow(id);
        else document.getElementById('addRequirementBtn').focus();
        saveRequirementListState();
    }
    function shell(id) {
        const ctx = {id, tab:'description', revisions:[], rounds:[], generation:0, readyTabs:new Set()}; current = ctx; form = null; linkForm = null;
        if (full) document.title = `${id ? `Требование #${id}` : 'Создать требование'} — TraceReq`;
        show(); root().replaceChildren(); root().scrollTop = 0;
        if (!full) {
            selectedRequirementId = id;
            document.querySelectorAll('.trq-requirements-table tbody tr').forEach(row =>
                row.classList.toggle('selected', row.dataset.requirementId === String(id)));
            const handle = node('div', undefined, root(), 'trq-card-resize'); handle.tabIndex = 0; handle.setAttribute('role', 'separator'); handle.setAttribute('aria-label', 'Ширина карточки'); handle.setAttribute('aria-orientation', 'vertical');
            handle.setAttribute('aria-valuemin', '360');
            handle.setAttribute('aria-valuemax', String(maxCardWidth()));
            handle.setAttribute('aria-valuenow', String(Math.round(root().getBoundingClientRect().width)));
            const update = width => rememberWidth(resize(width));
            handle.onpointerdown = event => { event.preventDefault(); handle.setPointerCapture(event.pointerId); handle.onpointermove = move => update(root().getBoundingClientRect().right - move.clientX); };
            handle.onpointerup = event => { handle.releasePointerCapture(event.pointerId); handle.onpointermove = null; };
            handle.onlostpointercapture = () => { handle.onpointermove = null; };
            handle.onkeydown = event => { if (['ArrowLeft','ArrowRight'].includes(event.key)) { event.preventDefault(); update(root().getBoundingClientRect().width + (event.key === 'ArrowLeft' ? 20 : -20)); } };
        }
        const header = node('header', undefined, root(), 'trq-card-header');
        ctx.heading = node(full ? 'h1' : 'h2', id ? `Требование #${id}` : 'Создать требование', header);
        ctx.heading.tabIndex = -1;
        ctx.heading.focus({preventScroll: !full && getComputedStyle(root()).position === 'sticky'});
        const tools = node('div', undefined, header, 'trq-card-tools');
        ctx.tools = tools;
        if (trail.length) action(`Назад к #${trail.at(-1).id}`, tools, async () => {
            if (!await canLeave()) return;
            const previous = trail.pop(); await open(previous.id, {...previous, keepTrail:true, skipGuard:true});
        });
        if (!full) action('Развернуть', tools, expand);
        action(full ? 'К списку' : 'Закрыть', tools, close);
        ctx.error = node('p', '', root(), 'error-text'); ctx.error.setAttribute('role', 'alert');
        ctx.feedback = node('p', '', root(), 'trq-card-feedback'); ctx.feedback.setAttribute('role', 'status');
        ctx.notice = node('div', undefined, root(), 'trq-card-notice'); ctx.notice.hidden = true;
        ctx.selectors = node('div', undefined, root(), 'trq-revision-selectors');
        const columns = node('div', undefined, root(), 'trq-card-columns');
        ctx.main = node('div', undefined, columns, 'trq-card-main');
        ctx.viewer = node('div', undefined, ctx.main);
        ctx.editHost = node('div', undefined, ctx.main); ctx.editHost.hidden = true;
        ctx.comments = node('aside', undefined, columns, 'trq-card-comments');
        return ctx;
    }
    async function allRevisions(id) {
        let cursor = null, result = [];
        do {
            const items = await request(`${base(id)}/revisions?limit=100${cursor ? `&before_id=${cursor}` : ''}`);
            result.push(...items); if (items.length < 100) break; cursor = items.at(-1).id;
        } while (true);
        return result;
    }
    async function allRounds(id) {
        let cursor = null, result = [];
        do {
            const items = await request(`${base(id)}/approval-rounds?limit=100${cursor ? `&before_id=${cursor}` : ''}`);
            result.push(...items); if (items.length < 100) break; cursor = items.at(-1).id;
        } while (true);
        return result;
    }
    async function open(id, options = {}) {
        const previous = current;
        if (!options.skipGuard && !await canLeave()) return false;
        previous?.analysisDispose?.();
        if (!full && typeof saveRequirementListState === 'function') saveRequirementListState();
        if (previous?.id === id) options = {version:previous.version?.value, revision:previous.revision?.id, tab:previous.tab, ...options};
        if (previous?.id !== id && !options.keepTrail) trail = [];
        const ctx = shell(id);
        ctx.jiraData = window.JiraTasks?.load(id);
        ctx.tab = options.tab || 'description';
        node('p', 'Загрузка требования…', ctx.viewer);
        try {
            const [req, proposals, revisions, rounds, types] = await Promise.all([request(base(id)), request(`${base(id)}/proposals`), allRevisions(id), allRounds(id), request('/catalogs/requirement_type')]);
            if (current !== ctx) return false;
            Object.assign(ctx, {req, proposals, revisions, rounds, types});
            if ((window.CURRENT_PROJECT_PERMISSIONS || []).includes('archive_requirement')) {
                action('В архив', ctx.tools, async () => {
                    if (!window.confirm(`Архивировать требование #${id}? Через неделю оно будет удалено.`)) return;
                    if (!await canLeave()) return;
                    await request(`${base(id)}/archive`, {method:'POST'});
                    window.location.assign(`/project/${window.CURRENT_PROJECT_ID}/archive`);
                });
            }
            ctx.viewer.replaceChildren();
            const label = node('label', 'Версия требования', ctx.selectors, 'field'); ctx.version = node('select', undefined, label);
            if (req.active_revision_id) ctx.version.add(new Option('Действующая редакция', 'active'));
            proposals.forEach(p => ctx.version.add(new Option(`Предложение #${p.id} · ${p.creator_name} · ${date(p.created_at)} · ${states[p.review_state] || p.review_state}`, p.id)));
            ctx.version.value = RequirementVersions.initialVersion(req, proposals, revisions, options.revision, options.version);
            const revisionLabel = node('label', 'Редакция', ctx.selectors, 'field'); ctx.revisionSelect = node('select', undefined, revisionLabel);
            ctx.version.onchange = async () => {
                const next = ctx.version.value; ctx.version.value = ctx.versionValue;
                if (!await leaveLinks(ctx)) return;
                ctx.version.value = next;
                try { await selectVersion(ctx); } catch (error) { ctx.error.textContent = error.message; }
            };
            ctx.revisionSelect.onchange = async () => {
                const next = Number(ctx.revisionSelect.value); ctx.revisionSelect.value = String(ctx.revision.id);
                if (!await leaveLinks(ctx)) return;
                ctx.revisionSelect.value = String(next);
                try { await renderRevision(ctx, next); } catch (error) { ctx.error.textContent = error.message; }
            };
            if (req.requires_my_decision) { ctx.notice.hidden = false; node('span', 'Требуется ваше решение', ctx.notice); action('К согласованию', ctx.notice, async () => { if (await leaveLinks(ctx)) await showPendingRound(ctx); }); }
            if (options.pending && req.requires_my_decision) await showPendingRound(ctx);
            else await selectVersion(ctx, options.revision);
            if (current !== ctx) return false;
            if (options.message) ctx.feedback.textContent = options.message;
            await RequirementDiscussion.mount(ctx.comments, id);
            if (current !== ctx) return false;
            if (options.edit) await edit(options.draft);
            return true;
        } catch (error) {
            if (current === ctx) {
                ctx.selectors.hidden = true;
                ctx.viewer.replaceChildren();
                ctx.error.textContent = error.message;
                action('Повторить', ctx.viewer, () => open(id, {...options, skipGuard:true}));
                if (options.revision || options.version) action('Открыть актуальную версию', ctx.viewer, () => open(id, {version:null, revision:null, tab:'description'}));
            }
            return false;
        }
    }
    async function selectVersion(ctx, revisionId) {
        const active = ctx.version.value === 'active';
        const proposal = active ? null : ctx.proposals.find(item => item.id === Number(ctx.version.value));
        const revisions = active ? ctx.revisions.filter(item => item.id === ctx.req.active_revision_id) : ctx.revisions.filter(item => item.proposal_id === proposal?.id);
        ctx.revisionSelect.replaceChildren();
        revisions.forEach(item => ctx.revisionSelect.add(new Option(`#${item.number} · ${item.editor_name} · ${date(item.created_at)}`, item.id)));
        const selected = revisions.find(item => item.id === Number(revisionId ?? (active ? ctx.req.active_revision_id : proposal?.head_revision_id)));
        if (!selected) throw new Error('Редакция не найдена. Обновите карточку требования.');
        ctx.revisionSelect.value = String(selected.id);
        await renderRevision(ctx, selected.id);
    }
    async function renderRevision(ctx, revisionId) {
        if (ctx !== current) return;
        const revision = ctx.revisions.find(item => item.id === revisionId);
        if (!revision) return;
        ctx.analysisDispose?.();
        ctx.feedback.replaceChildren();
        ctx.versionValue = ctx.version.value;
        ctx.revision = revision; ctx.proposal = ctx.proposals.find(item => item.id === revision.proposal_id);
        ctx.readyTabs.clear(); ++ctx.generation; ctx.viewer.replaceChildren();
        const content = revision.content;
        const type = ctx.types.find(item => item.id === content.requirement_type_id);
        const heading = node('div', undefined, ctx.viewer, 'trq-title-group');
        const badge = node('span', type?.short_label || content.requirement_type, heading, 'trq-type-badge');
        if (/^#[0-9a-f]{6}$/i.test(type?.color || '')) badge.style.setProperty('--type-color', type.color);
        badge.title = content.requirement_type;
        node('h3', content.title, heading, 'trq-card-title');
        const isActive = revision.id === ctx.req.active_revision_id;
        const historical = revision.id !== ctx.proposal.head_revision_id;
        const kind = isActive ? 'Действующая редакция' : historical ? 'Прежняя редакция' : 'Предлагаемая редакция';
        const source = ctx.version.value === 'active' ? ` · Предложение #${ctx.proposal.id}` : '';
        node('p', `${kind} №${revision.number} · ID ${revision.id}${source}`, ctx.viewer, isActive ? 'trq-revision-active' : 'trq-revision-proposed');
        const status = node('div', undefined, ctx.viewer, 'trq-card-status');
        node('strong', content.status, node('span', 'Статус ', status));
        const review = node('span', historical ? 'Предложение сейчас ' : 'Согласование ', status);
        node('strong', states[ctx.proposal.review_state] || 'Не начато', review);
        const hint = RequirementVersions.nextStep(ctx.proposal, revision, ctx.rounds, window.CURRENT_PROJECT_PERMISSIONS, isActive);
        if (hint) node('p', hint, ctx.viewer, 'trq-next-step');
        if ((window.CURRENT_PROJECT_PERMISSIONS || []).includes('analyze_requirement')) {
            const analysis = node('details', undefined, ctx.viewer, 'trq-analysis');
            node('summary', `Анализ ИИ · редакция ID ${revision.id}`, analysis);
            const git = window.AnalysisGit.mount(analysis, window.CURRENT_PROJECT_ID);
            const qualityHost = node('section', undefined, analysis);
            const disposeQuality = RequirementAnalysis.mount(qualityHost, ctx.id, revision.id, git);
            const changeHost = node('section', undefined, analysis);
            const disposeChanges = RequirementChangeAnalysis.mount(changeHost, ctx.req, revision.id, git);
            ctx.analysisDispose = () => { git.dispose(); disposeChanges(); disposeQuality(); };
        }
        if (ctx.version.value !== 'active') node('p', `Предложение #${ctx.proposal.id} · ${ctx.proposal.creator_name} · ${date(ctx.proposal.created_at)}`, ctx.viewer, 'trq-card-meta');
        const actions = node('div', undefined, ctx.viewer, 'trq-card-actions');
        const copy = action('Копировать ссылку', actions, async () => {
            const url = RequirementVersions.link(window.location.origin, window.CURRENT_PROJECT_ID, ctx.id, revision.id);
            try {
                await navigator.clipboard.writeText(url);
                if (ctx.revision === revision) ctx.feedback.textContent = `Ссылка на редакцию ID ${revision.id} скопирована.`;
            } catch {
                if (ctx.revision !== revision) return;
                ctx.feedback.textContent = 'Скопируйте ссылку вручную.';
                const field = node('input', undefined, ctx.feedback);
                field.setAttribute('aria-label', 'Ссылка на редакцию');
                field.readOnly = true; field.value = url; field.select();
            }
        });
        copy.setAttribute('aria-label', 'Скопировать ссылку на редакцию');
        const graphLink = node('a', 'Граф связей', actions, 'btn btn-secondary'); graphLink.href = `/project/${window.CURRENT_PROJECT_ID}?view=mindmap&requirement=${ctx.id}`;
        const reason = ctx.version.value === 'active' ? 'Выберите предложение для редактирования. Для изменения действующей редакции создайте предложение.' : RequirementForm.editReason(ctx.req, ctx.proposal, revision, ctx.rounds);
        if (RequirementForm.canEdit(ctx.req)) {
            const editButton = action('Редактировать', actions, async () => { if (await leaveLinks(ctx)) await edit(); }, true); editButton.disabled = !!reason; editButton.title = reason;
            action('Создать предложение', actions, async () => { if (await leaveLinks(ctx)) await newProposal(ctx); });
            if (reason) node('p', reason, ctx.viewer, 'trq-action-reason');
        }
        const tabs = node('div', undefined, ctx.viewer, 'trq-card-tabs'); tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Данные требования');
        ctx.panes = {}; ctx.tabs = {};
        for (const [key, text] of [['description','Описание'],['links','Связи'],['jira','Jira'],['approval','Согласование'],['history','История']]) {
            const button = action(text, tabs, async () => { if (ctx.tab === key || await leaveLinks(ctx)) await selectTab(ctx, key); }); button.setAttribute('role', 'tab'); button.id = `requirement-tab-${key}`; button.setAttribute('aria-controls', `requirement-pane-${key}`); ctx.tabs[key] = button;
            const pane = node('section', undefined, ctx.viewer, 'trq-card-pane'); pane.id = `requirement-pane-${key}`; pane.setAttribute('role','tabpanel'); pane.setAttribute('aria-labelledby',button.id); ctx.panes[key] = pane;
        }
        tabs.onkeydown = async event => {
            const keys = Object.keys(ctx.tabs);
            const index = keys.indexOf(ctx.tab);
            const next = {ArrowLeft:(index+keys.length-1)%keys.length, ArrowRight:(index+1)%keys.length, Home:0, End:keys.length-1}[event.key];
            if (next === undefined) return;
            event.preventDefault();
            if (!await leaveLinks(ctx)) return;
            ctx.tabs[keys[next]].focus();
            await selectTab(ctx, keys[next]);
        };
        const description = ctx.panes.description;
        node('p', content.description || 'Описание не заполнено.', description, 'trq-requirement-description');
        const attributes = node('dl', undefined, description, 'trq-requirement-attributes');
        for (const [name, value] of [['Тип',content.requirement_type],['Приоритет',content.priority],['Автор',ctx.req.author],['Источники',(content.sources || []).map(item => item.username).join(', ') || content.legacy_source || 'Не указаны'],['Редактор',`${revision.editor_name} · ${RequirementForm.roles[revision.editor_role] || revision.editor_role}`],['Дата редакции',date(revision.created_at)]]) {
            node('dt', name, attributes); node('dd', value, attributes);
        }
        ctx.readyTabs.add('description');
        await selectTab(ctx, ctx.tab);
    }
    async function selectTab(ctx, key) {
        if (current !== ctx) return;
        ctx.tab = key;
        if (full) window.history.replaceState(null, '', detailUrl(ctx));
        for (const name of Object.keys(ctx.panes)) {
            ctx.panes[name].hidden = name !== key;
            ctx.tabs[name].tabIndex = name === key ? 0 : -1;
            ctx.tabs[name].setAttribute('aria-selected', String(name === key));
        }
        if (ctx.readyTabs.has(key)) return;
        const generation = ctx.generation, host = ctx.panes[key], detached = document.createElement('div');
        host.textContent = 'Загрузка…'; ctx.readyTabs.add(key);
        try {
            if (key === 'approval') {
                node('p', `Выбрана редакция #${ctx.revision.number} (ID ${ctx.revision.id}) предложения #${ctx.proposal.id}`, detached);
                const process = node('div', undefined, detached);
                await ApprovalWorkflow.mount(process, ctx.req, ctx.proposal, ctx.revision);
                await RequirementEscalations.mount(detached, ctx.req);
            } else if (key === 'jira') await JiraTasks.mount(detached, ctx.req, ctx.jiraData, data => { ctx.jiraData = Promise.resolve(data); });
            else if (key === 'links') await renderLinks(ctx, detached);
            else if (key === 'history') {
                const entries = await request(`${base(ctx.id)}/history`);
                if (!entries.length) node('p', 'История изменений пуста.', detached);
                for (const entry of [...entries].reverse()) {
                    const article = node('article', undefined, detached, 'trq-history-entry');
                    node('strong', `${entry.changed_by || 'Система'} · ${date(entry.changed_at)}`, article);
                    const events = {CREATE:'Создано требование',UPDATE:'Сохранена редакция',PROPOSAL_CREATE:'Создано предложение',ANALYST_REVIEW:'Рассмотрено аналитиком',APPROVAL_CONFIGURE:'Изменены настройки согласования',APPROVAL_START:'Начато согласование',APPROVAL_DECISION:'Принято решение',REVISION_PUBLISH:'Опубликована редакция',CHANGE_CONFIRM:'Подтверждено изменение',ESCALATION_OPEN:'Открыта эскалация',ESCALATION_DISCUSS:'Обсуждение эскалации',ESCALATION_CLOSE:'Завершена эскалация',ARCHIVE:'Отправлено в архив',RESTORE:'Восстановлено из архива'};
                    node('p', events[entry.change_type] || 'Изменено требование', article);
                    if (entry.change_type === 'ARCHIVE' || entry.change_type === 'RESTORE') continue;
                    const labels = {title:'Название',description:'Описание',requirement_type:'Тип',status:'Статус',priority:'Приоритет',sources:'Источники',source:'Прежний источник',legacy_source:'Прежний источник',author:'Автор',creator_role:'Роль создания',editor_role:'Роль редактора',proposal_id:'Предложение',revision_id:'Редакция',previous_revision_id:'Прежняя редакция',target_revision_id:'Обсуждаемая редакция',round_id:'Раунд',mode:'Режим',approver_ids:'Согласующие',action:'Решение',comment:'Комментарий',reason:'Основание',resolution:'Завершение',outcome:'Результат'};
                    for (const [label, value] of [['До изменения',entry.old_values],['После изменения',entry.new_values]]) if (value) {
                        node('h4',label,article); const details = node('dl',undefined,article,'trq-requirement-attributes');
                        for (const [key, name] of Object.entries(labels)) {
                            if (!(key in value)) continue;
                            if (entry.old_values && entry.new_values && JSON.stringify(entry.old_values[key]) === JSON.stringify(entry.new_values[key])) continue;
                            let text = value[key];
                            if (Array.isArray(text)) text = text.map(item => typeof item === 'object' ? item.username : `#${item}`).join(', ');
                            const terms = {all:'Все',one:'Один',approve:'Утвердить',return:'Вернуть на доработку',reject:'Отклонить',accept:'Принять предложение',published:'Опубликована редакция',approved:'Утверждено',returned:'На доработке',rejected:'Отклонено',closed:'Завершено',without_change:'Без изменения'};
                            if (key.endsWith('_role')) text = RequirementForm.roles[text] || text;
                            if (['mode','action','resolution','outcome'].includes(key)) text = terms[text] || text;
                            node('dt',name,details); node('dd',text == null || text === '' ? 'Не указано' : String(text),details);
                        }
                    }
                }
            }
            if (current === ctx && ctx.generation === generation) host.replaceChildren(detached);
        } catch (error) { if (current === ctx && ctx.generation === generation) { ctx.readyTabs.delete(key); host.textContent = error.message; action('Повторить', host, () => selectTab(ctx, key)); } }
    }
    async function leaveLinks(ctx) {
        if (linkForm) {
            if (!await canLeave()) return false;
            if (current !== ctx) return false;
            linkForm?.discard(); linkForm = null;
        }
        return current === ctx;
    }
    async function renderLinks(ctx, parent) {
        return RequirementLinks.mount(parent, ctx.req, {
            onEditor:editor => { if (current === ctx) linkForm = editor; },
            onOpen:async id => {
                if (!await canLeave()) return;
                trail.push({id:ctx.id, version:ctx.version.value, revision:ctx.revision.id, tab:'links'});
                await open(id, {keepTrail:true, skipGuard:true});
            },
            onChanged:async () => {
                linkForm = null;
                await loadRequirements();
                ctx.req = await request(base(ctx.id));
                ctx.readyTabs.delete('links');
                await selectTab(ctx, 'links');
            },
        });
    }
    async function showPendingRound(ctx) {
        const round = ctx.rounds.find(item => item.state === 'open');
        if (!round) throw new Error('Раунд завершён. Обновите карточку.');
        ctx.tab = 'approval';
        ctx.version.value = String(round.proposal_id);
        await selectVersion(ctx, round.revision_id);
        if (ctx === current) ctx.tabs.approval.focus();
    }
    async function edit(draft) {
        const ctx = current;
        const reason = RequirementForm.editReason(ctx.req, ctx.proposal, ctx.revision, ctx.rounds);
        if (reason) throw new Error(reason);
        await mountForm(ctx, draft);
    }
    async function mountForm(ctx, draft) {
        ctx.viewer.hidden = true; ctx.selectors.hidden = true; ctx.notice.hidden = true; ctx.editHost.hidden = false; ctx.editHost.replaceChildren(); pendingForm = true;
        ctx.error.textContent = '';
        ctx.feedback.textContent = 'Загрузка формы…';
        try {
            const mounted = await RequirementForm.mount(ctx.editHost, {
                req:ctx.req, proposal:ctx.proposal, revision:ctx.revision, draft,
                onSave:async result => {
                    form = null;
                    if (typeof loadRequirements === 'function') await loadRequirements();
                    if (!ctx.id) {
                        if (full) { transferring = true; window.location.replace(`/project/${window.CURRENT_PROJECT_ID}/requirements/${result.id}`); }
                        else await open(result.id, {skipGuard:true, message:'Требование создано.'});
                    } else await open(ctx.id, {version:String(ctx.proposal.id), revision:result.id, tab:'description', skipGuard:true, message:'Редакция сохранена.'});
                },
                onCancel:async () => {
                    if (!await canLeave()) return;
                    form = null;
                    if (!ctx.id) return close();
                    ctx.editHost.hidden = true; ctx.editHost.replaceChildren(); ctx.viewer.hidden = false; ctx.selectors.hidden = false; ctx.notice.hidden = !ctx.req.requires_my_decision;
                },
            });
            if (current === ctx) form = mounted;
        } catch (error) { ctx.editHost.replaceChildren(); ctx.error.textContent = error.message; action('Повторить загрузку формы', ctx.editHost, () => mountForm(ctx, draft)); }
        finally { pendingForm = false; ctx.feedback.textContent = ''; }
    }
    async function create(draft) {
        if (!await canLeave()) return;
        if (!full && typeof saveRequirementListState === 'function') saveRequirementListState();
        const ctx = shell(null); ctx.comments.hidden = true; ctx.selectors.hidden = true;
        await mountForm(ctx, draft);
    }
    async function newProposal(ctx) {
        const roles = await request('/creation-roles');
        const dialog = node('dialog', undefined, document.body, 'trq-unsaved-dialog');
        dialog.setAttribute('aria-label', 'Создать предложение');
        node('h2', 'Создать предложение', dialog);
        node('p', ctx.req.active_revision_id ? `Основание: действующая редакция ID ${ctx.req.active_revision_id}` : `Основание: выбранная редакция ID ${ctx.revision.id}`, dialog);
        const label = node('label','Роль создания',dialog,'field'), select = node('select',undefined,label);
        if (roles.length > 1) select.add(new Option('Выберите роль',''));
        roles.forEach(role => select.add(new Option(RequirementForm.roles[role] || role,role)));
        const error = node('p','',dialog,'error-text');
        error.setAttribute('role','alert');
        const buttons = node('div',undefined,dialog,'trq-form-actions');
        const submit = action('Создать предложение', buttons, async () => {
            if (!select.value) { error.textContent = 'Выберите роль создания.'; return; }
            submit.disabled = true;
            try {
                const proposal = await request(`${base(ctx.id)}/proposals`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({base_revision_id:ctx.req.active_revision_id || ctx.revision.id,creator_role:select.value})});
                dialog.close(); dialog.remove();
                await open(ctx.id,{version:String(proposal.id),revision:proposal.head_revision_id,edit:true,skipGuard:true});
            } catch (failure) { error.textContent = failure.message; submit.disabled = false; }
        }, true);
        action('Отмена',buttons,()=>{dialog.close();dialog.remove();});
        dialog.addEventListener('cancel',()=>dialog.remove()); dialog.showModal();
    }
    function detailUrl(ctx) {
        const url = new URL(`/project/${window.CURRENT_PROJECT_ID}/requirements/${ctx.id || 'new'}`, window.location.origin);
        if (ctx.version) url.searchParams.set('version',ctx.version.value);
        if (ctx.revision) url.searchParams.set('revision',ctx.revision.id);
        url.searchParams.set('tab',ctx.tab); return url;
    }
    async function expand() {
        if (pendingForm || (form || linkForm)?.isSaving()) return;
        if (linkForm && !await leaveLinks(current)) return;
        const url = detailUrl(current);
        if (form) {
            sessionStorage.setItem(draftKey, JSON.stringify({id:current.id,values:form.values(),version:current.version?.value,revision:current.revision?.id}));
            url.searchParams.set('draft','1');
        }
        transferring = true; window.location.assign(url.href);
    }
    async function refresh(ids) { if (current?.id && ids.includes(current.id)) await open(current.id); }
    async function init() {
        root().addEventListener('keydown', event => {
            if (!full && event.key === 'Escape' && !event.defaultPrevented && !event.target.matches('select, input[type=search]')) {
                event.preventDefault();
                close();
            }
        });
        window.addEventListener('beforeunload', event => { if (!transferring && dirty()) { event.preventDefault(); event.returnValue = ''; } });
        window.addEventListener('resize', () => { if (!full && current) { resize(root().getBoundingClientRect().width); fitHeight(); } });
        window.addEventListener('scroll', fitHeight, {passive:true});
        document.addEventListener('click', async event => {
            const logout = event.target.closest('[data-logout]');
            if (logout && !approvedLogout && (dirty() || pendingForm || (form || linkForm)?.isSaving())) {
                event.preventDefault(); event.stopImmediatePropagation();
                if (await canLeave()) { approvedLogout = true; transferring = true; logout.click(); }
                return;
            }
            const link = event.target.closest('a[href]');
            if (!link || link.hasAttribute('download') || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || link.target === '_blank' || (!dirty() && !pendingForm && !(form || linkForm)?.isSaving())) return;
            event.preventDefault(); event.stopImmediatePropagation();
            if (await canLeave()) { transferring = true; window.location.assign(link.href); }
        }, true);
        if (!full) return;
        const params = new URLSearchParams(window.location.search);
        let draft = null;
        if (params.get('draft') === '1') {
            try { draft = JSON.parse(sessionStorage.getItem(draftKey)); } catch (_) {}
            if (draft?.id !== (window.INITIAL_REQUIREMENT_ID || null)) draft = null;
        }
        if (window.NEW_REQUIREMENT_PAGE) await create(draft?.values);
        else await open(window.INITIAL_REQUIREMENT_ID, {version:draft?.version || params.get('version') || undefined, revision:draft?.revision ?? params.get('revision') ?? undefined, tab:['links','jira','approval','history'].includes(params.get('tab'))?params.get('tab'):'description',edit:!!draft,draft:draft?.values});
        if (draft && form) { sessionStorage.removeItem(draftKey); params.delete('draft'); window.history.replaceState(null,'',window.location.pathname + (params.size ? '?' + params : '')); }
    }
    document.addEventListener('DOMContentLoaded', init);
    return {open, create, close, canLeave, edit, refresh, isFull:full};
})();
