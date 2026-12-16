'use strict';

window.AnalysisPreview = (() => {
    const exclusions = {
        source_count: 'Достигнут лимит числа источников',
        source_bytes: 'Недостаточно места в бюджете редакций',
        request_bytes: 'Превышен бюджет запроса с резервом для проверки',
    };
    function add(host, tag, text) {
        const el = document.createElement(tag);
        if (text !== undefined) el.textContent = text;
        host.append(el);
        return el;
    }

    function render(host, projectId, data) {
        const {target, context, scope, candidates} = data;
        const selected = new Map(context.map(source => [source.revision_id, source]));
        add(host, 'p', `Выбрано ${scope.selected_count} из ${scope.matching_count}. Всего других действующих требований — ${scope.eligible_count}. Лимит источников — ${scope.selection_limit}. Бюджет редакций — ${scope.source_byte_limit} байт.`);
        add(host, 'p', 'Только требования по сохранённым настройкам проекта. При запуске добавятся инструкции и формальные признаки. Код Git отбирается отдельно.');
        function sourceTitle(parent, item) {
            const link = add(parent, 'a', `#${item.requirement_id} · ${item.title} · редакция ID ${item.revision_id}`);
            link.href = RequirementVersions.link(window.location.origin, projectId, item.requirement_id, item.revision_id);
            link.target = '_blank';
            link.rel = 'noopener';
        }
        const base = add(host, 'details');
        add(base, 'summary', 'Выбранная редакция');
        sourceTitle(base, target);
        add(base, 'p', target.description);
        if (!selected.size) add(host, 'p', 'Для сравнения нет подходящих редакций в пределах бюджета.');
        const included = add(host, 'ol');
        const excluded = candidates.filter(item => item.excluded_by);
        for (const item of candidates) {
            if (item.excluded_by) continue;
            const row = add(included, 'li');
            sourceTitle(row, item);
            add(row, 'p', item.reasons.join(' · '));
            const details = add(row, 'details');
            add(details, 'summary', 'Текст в запросе');
            add(details, 'p', selected.get(item.revision_id).description);
        }
        if (!excluded.length) return;
        const more = add(host, 'details');
        add(more, 'summary', `Не вошли в запрос (${excluded.length})`);
        const list = add(more, 'ol');
        let offset = 0;
        const next = add(more, 'button', 'Показать ещё');
        next.className = 'btn btn-secondary';
        next.type = 'button';
        next.onclick = () => {
            for (const item of excluded.slice(offset, offset + 25)) {
                const row = add(list, 'li');
                sourceTitle(row, item);
                add(row, 'p', item.reasons.join(' · '));
                add(row, 'strong', exclusions[item.excluded_by]);
                offset++;
            }
            next.hidden = offset === excluded.length;
        };
        next.onclick();
    }

    function mount(host, projectId, requirementId, revisionId) {
        const panel = add(host, 'section');
        panel.className = 'trq-analysis-preview';
        const button = add(panel, 'button', 'Предпросмотр контекста без запуска ИИ');
        button.type = 'button';
        button.className = 'btn btn-secondary';
        const status = add(panel, 'p', '');
        status.setAttribute('role', 'status');
        const output = add(panel, 'div');
        const controller = new AbortController();
        button.onclick = async () => {
            if (button.disabled || controller.signal.aborted) return;
            button.disabled = true;
            output.replaceChildren();
            status.textContent = 'Отбор редакций…';
            try {
                const response = await TraceReqAuth.fetch(
                    `/api/projects/${projectId}/requirements/${requirementId}/revisions/${revisionId}/analysis-preview`,
                    {signal:controller.signal}
                );
                const data = await response.json();
                if (controller.signal.aborted) return;
                if (!response.ok) throw new Error(data.error || 'Не удалось подготовить контекст.');
                render(output, projectId, data);
                status.textContent = `Контекст для редакции ID ${revisionId}`;
            } catch (error) {
                if (!controller.signal.aborted) status.textContent = error.message;
            } finally { button.disabled = false; }
        };
        return () => controller.abort();
    }

    return {mount};
})();
