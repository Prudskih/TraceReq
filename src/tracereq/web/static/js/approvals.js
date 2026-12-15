/* Согласование привязано к точным ID ветки, редакции и раунда. */
window.ApprovalWorkflow = (() => {
    const states = {draft: 'Черновик', analyst_review: 'Ожидает аналитика', reviewed: 'Рассмотрено аналитиком',
        review_rejected: 'Отклонено аналитиком — нужна новая ветка', in_approval: 'На согласовании',
        open: 'Открыт', approved: 'Утверждено', returned: 'На доработке', rejected: 'Отклонено',
        change_review: 'Изменение стейкхолдера ожидает аналитика', change_escalated: 'Изменение направлено на повторное согласование'};
    const actions = {approve: 'Утвердить', return: 'Вернуть на доработку', reject: 'Отклонить'};
    const api = path => `/api/projects/${window.CURRENT_PROJECT_ID}${path}`;
    const can = permission => window.CURRENT_PROJECT_PERMISSIONS.includes(permission);
    const date = value => value ? new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(value) ? value : value + 'Z').toLocaleString() : 'дата неизвестна';
    async function request(path, method = 'GET', body) {
        const response = await TraceReqAuth.fetch(api(path), {method,
            ...(body ? {headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {})});
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Ошибка согласования');
        return data;
    }
    function node(tag, text, parent) {
        const element = document.createElement(tag);
        if (text !== undefined) element.textContent = text;
        parent?.append(element);
        return element;
    }
    function button(text, parent, action, status) {
        const item = node('button', text, parent); item.type = 'button'; item.className = 'btn btn-secondary';
        item.onclick = async () => {
            item.disabled = true;
            try { await action(); }
            catch (error) { status.textContent = error.message; }
            finally { item.disabled = false; }
        };
        return item;
    }
    function decisions(parent, run, status) {
        const label = node('label', 'Комментарий для возврата или отклонения', parent);
        const comment = node('textarea', undefined, label);
        for (const [action, title] of Object.entries(actions)) button(title, parent, async () => {
            if (action !== 'approve' && !comment.value.trim()) { comment.focus(); throw new Error('Укажите причину решения'); }
            await run({action, comment: comment.value});
        }, status);
    }
    async function mount(parent, req, proposal, selectedRevision = null) {
        const view = document.createElement('div');
        view.className = 'approval-workflow';
        parent.replaceChildren(view);
        parent = view;
        node('h3', 'Рассмотрение и согласование', parent);
        node('p', `Состояние предложения: ${states[proposal.review_state] || proposal.review_state}`, parent);
        const status = node('p', undefined, parent); status.setAttribute('role', 'status');
        const base = `/requirements/${req.id}`;
        const branch = `${base}/proposals/${proposal.id}`;
        async function refresh(message) {
            await loadRequirements();
            if (view.isConnected) await viewRequirementDetail(req.id, {message, tab:'approval'});
        }
        const [config, candidates, initialRounds, reviews, head] = await Promise.all([
            request(branch + '/approval-settings'), request(branch + '/approval-candidates'),
            request(base + '/approval-rounds?limit=50'), request(branch + '/reviews'), request(base + `/revisions/${proposal.head_revision_id}`)]);
        const active = initialRounds.find(round => round.state === 'open');
        const locked = active?.proposal_id === proposal.id;
        if (active) node('p', `Открыт раунд #${active.id} для предложения #${active.proposal_id}. До завершения редакция и настройки этого раунда зафиксированы.`, parent);
        const creator = proposal.created_by_user_id === window.CURRENT_USER_ID;
        const admin = can('assign_roles');
        const stale = head.id !== req.active_revision_id && head.base_active_revision_id !== req.active_revision_id;
        if (stale) node('p', 'Исходная действующая редакция изменилась. Создайте новую ветку от актуальной редакции.', parent);
        const historical = selectedRevision && selectedRevision.id !== head.id;
        if (historical) node('p', 'Просмотр прежней редакции. Для изменения настроек и действий выберите последнюю редакцию предложения.', parent);
        const mutable = !historical && !locked && !stale && proposal.review_state !== 'review_rejected';
        const chooseMode = mutable && (creator || admin);
        const choosePeople = mutable && (creator || can('start_approval'));
        if (mutable && !active && head.id !== req.active_revision_id && (!config.mode || !config.approver_ids.length)) {
            if (!config.mode) node('p', chooseMode ? 'Выберите режим согласования и сохраните настройки.' : 'Ожидается выбор режима автором предложения.', parent);
            if (!config.approver_ids.length) node('p', choosePeople ? 'Укажите согласующих до запуска раунда.' : 'Согласующие ещё не назначены.', parent);
        }
        const modeLabel = node('label', 'Режим согласования', parent);
        const mode = node('select', undefined, modeLabel);
        mode.add(new Option('Не выбран', '')); mode.add(new Option('Все согласующие', 'all')); mode.add(new Option('Один согласующий', 'one'));
        mode.value = config.mode || ''; mode.disabled = !chooseMode;
        const peopleLabel = node('label', 'Согласующие', parent);
        const people = node('select', undefined, peopleLabel); people.multiple = true; people.disabled = !choosePeople;
        const available = new Map(candidates.map(user => [user.id, user]));
        for (const id of config.approver_ids) if (!available.has(id)) available.set(id, {id, username: `Участник #${id} (больше не подходит)`});
        available.forEach(user => people.add(new Option(user.display_name ? `${user.display_name} (${user.username})` : user.username, user.id, false, config.approver_ids.includes(user.id))));
        if (chooseMode || choosePeople) button('Сохранить настройки', parent, async () => {
            const data = {expected_version: config.version};
            if (chooseMode && mode.value) data.mode = mode.value;
            if (choosePeople) data.approver_ids = Array.from(people.selectedOptions, option => Number(option.value));
            await request(branch + '/approval-settings', 'PUT', data);
            await refresh('Настройки согласования сохранены.');
        }, status);
        if (can('review_requirement') && mutable && head.id !== req.active_revision_id && ['draft', 'analyst_review'].includes(proposal.review_state)) {
            node('h4', 'Рассмотрение аналитиком', parent);
            const label = node('label', 'Обоснование возврата или отклонения', parent);
            const comment = node('textarea', undefined, label);
            for (const [action, title] of [['accept', 'Принять предложение'], ['return', 'Вернуть на доработку'], ['reject', 'Отклонить предложение']]) button(title, parent, async () => {
                if (action !== 'accept' && !comment.value.trim()) { comment.focus(); throw new Error('Укажите причину'); }
                await request(branch + '/reviews', 'POST', {expected_revision_id: proposal.head_revision_id, action, comment: comment.value});
                await refresh('Результат рассмотрения сохранён.');
            }, status);
        }
        if (can('review_requirement') && req.active_revision_id && mutable && proposal.review_state === 'change_review') {
            node('h4', 'Рассмотрение изменения стейкхолдера', parent);
            const reason = node('textarea', undefined, parent); reason.setAttribute('aria-label', 'Обоснование эскалации');
            button('Подтвердить и опубликовать изменение', parent, async () => {
                await request(branch + '/confirm-change', 'POST', {expected_revision_id: head.id});
                await refresh('Изменение опубликовано.');
            }, status);
            button('Эскалировать на повторное согласование', parent, async () => {
                if (!reason.value.trim()) throw new Error('Укажите основание эскалации');
                await request(branch + '/escalate-change', 'POST', {expected_revision_id: head.id, reason: reason.value});
                await refresh('Изменение передано на повторное согласование.');
            }, status);
        }
        if (can('start_approval') && mutable && head.id !== req.active_revision_id && !active && config.mode && config.approver_ids.length && ['draft', 'reviewed', 'change_escalated'].includes(proposal.review_state)) {
            const start = button('Начать согласование', parent, async () => {
                await request(branch + '/approval-rounds', 'POST', {expected_revision_id: proposal.head_revision_id, expected_configuration_version: config.version});
                await refresh('Раунд согласования начат.');
            }, status);
            for (const field of [mode, people]) field.onchange = () => {
                start.disabled = true;
                status.textContent = 'Сохраните изменённые настройки перед запуском согласования.';
            };
        }
        for (const review of reviews) {
            if (selectedRevision && review.revision_id !== selectedRevision.id) continue;
            node('p', `Рассмотрение редакции #${review.revision_id}: ${review.reviewer_name} · ${date(review.created_at)} · ${review.action === 'accept' ? 'Принято' : review.action === 'return' ? 'Возвращено' : 'Отклонено'} · ${review.comment}`, parent);
        }
        const history = node('div', undefined, parent);
        node('h4', 'Раунды и решения', history);
        const roundsSelect = node('select', undefined, history); roundsSelect.setAttribute('aria-label', 'Раунд согласования');
        const roundDetail = node('div', undefined, history);
        let rounds = initialRounds;
        let cursor = initialRounds.at(-1)?.id;
        function addRounds(items) { items.filter(round => round.proposal_id === proposal.id && (!selectedRevision || round.revision_id === selectedRevision.id)).forEach(round => roundsSelect.add(new Option(`Раунд #${round.id} · ветка #${round.proposal_id} · редакция #${round.revision_id} · ${states[round.state] || round.state}`, round.id))); }
        addRounds(initialRounds);
        async function showRound() {
            roundDetail.replaceChildren();
            if (!roundsSelect.value) return;
            const requested = roundsSelect.value;
            const data = await request(base + `/approval-rounds/${requested}`);
            if (requested !== roundsSelect.value) return;
            if (String(data.round.id) !== requested || data.round.proposal_id !== proposal.id ||
                (selectedRevision && data.round.revision_id !== selectedRevision.id)) {
                throw new Error('Раунд не соответствует выбранной редакции. Обновите карточку.');
            }
            node('p', `Режим: ${data.round.mode === 'all' ? 'все' : 'один'}. Согласующие: ${data.round.approvers.map(user => user.username).join(', ')}. Начат: ${data.round.started_by_name} · ${date(data.round.started_at)}`, roundDetail);
            for (const decision of data.decisions) node('p', `${decision.username}: ${actions[decision.action]} · ${date(decision.created_at)} · ${decision.comment}`, roundDetail);
            if (data.round.state === 'open' && can('decide_approval') && data.round.approvers.some(user => user.user_id === window.CURRENT_USER_ID)
                && !data.decisions.some(item => item.user_id === window.CURRENT_USER_ID)) {
                decisions(roundDetail, async body => {
                    await request(base + `/approval-rounds/${data.round.id}/decisions`, 'POST', body);
                    await refresh(`Решение по редакции ID ${data.round.revision_id} сохранено.`);
                }, status);
            }
        }
        roundsSelect.onchange = () => showRound().catch(error => { status.textContent = error.message; });
        const more = button('Ещё раунды', history, async () => {
            const items = await request(base + `/approval-rounds?limit=50&before_id=${cursor}`);
            rounds = [...rounds, ...items]; addRounds(items); cursor = items.at(-1)?.id; more.hidden = items.length < 50;
        }, status);
        more.hidden = initialRounds.length < 50;
        if (!initialRounds.length) node('p', 'Раундов пока нет', history);
        await showRound();
        return {locked, terminal: stale || proposal.review_state === 'review_rejected'};
    }
    return {mount, selectionControl:(...args) => ApprovalBatch.selectionControl(...args)};
})();
