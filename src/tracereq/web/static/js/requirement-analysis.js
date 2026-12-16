'use strict';
window.RequirementAnalysis = (() => {
    const criteria = {atomicity:'Атомарность', completeness:'Полнота', unambiguity:'Однозначность', consistency:'Согласованность', verifiability:'Проверяемость', prioritization:'Наличие приоритета', traceability:'Трассируемость', understandability:'Понятность', modifiability:'Модифицируемость'};
    const statuses = {no_problem:'Проблем не обнаружено', potential_problem:'Возможная проблема', insufficient_data:'Недостаточно данных'};
    const relations = {contradiction:'Противоречие', duplicate:'Дублирование', overlap:'Частичное пересечение'};
    function node(tag, text, host) {
        const element = document.createElement(tag);
        if (text !== undefined) element.textContent = text;
        host.append(element); return element;
    }
    function quotes(items, host, projectId) {
        for (const item of items) {
            const quote = node('blockquote', item.text, host);
            const link = node('a', `Требование #${item.requirement_id}, редакция #${item.revision_id} (в новой вкладке)`, quote);
            link.href = `/project/${projectId}/requirements/${item.requirement_id}?revision=${item.revision_id}`;
            link.target = '_blank';
            link.rel = 'noopener';
        }
    }
    function render(report, host, projectId) {
        if (report.context_scope) {
            const scope = report.context_scope;
            node('p', `Контекст сравнения: ${scope.selected_count} из ${scope.eligible_count} других действующих требований. Учтены связи, ID, словоформы и глоссарий. Выводы ограничены этой выборкой.`, host);
        }
        for (const item of report.assessments) {
            const section = node('section', undefined, host);
            node('h4', `${criteria[item.criterion]}: ${statuses[item.status]}`, section);
            node('p', item.explanation, section);
            quotes(item.quotes, section, projectId);
            if (item.recommendation) node('p', item.recommendation, section);
        }
        node('h4', 'Связанные требования', host);
        if (!report.relations.length) node('p', report.context_scope?.selected_count === 0
            ? 'Нет источников для сравнения. Отсутствие дублей и противоречий не подтверждено.'
            : 'В переданном контексте связи не выявлены.', host);
        for (const item of report.relations) {
            node('h5', `${relations[item.kind]} с #${item.requirement_id}`, host);
            node('p', item.explanation, host); quotes(item.quotes, host, projectId);
        }
        if (report.suggested_text) {
            const label = node('label', 'Предлагаемый текст для ручного копирования', host);
            const text = node('textarea', undefined, label);
            text.readOnly = true; text.rows = 8; text.value = report.suggested_text;
        }
    }
    function mount(host, requirementId, revisionId, git) {
        const projectId = window.CURRENT_PROJECT_ID;
        const disposePreview = window.CAN_PREVIEW_ANALYSIS && window.AnalysisPreview.mount(host, projectId, requirementId, revisionId);
        const button = node('button', 'Анализировать ИИ', host); button.type = 'button'; button.className = 'btn btn-secondary';
        node('p', 'Сравнение с действующими редакциями проекта и кодом выбранных веток. Результат исчезнет при закрытии карточки или смене редакции.', host);
        const status = node('p', '', host); status.setAttribute('role', 'status');
        const output = node('div', undefined, host);
        let disposed = false, pending = false, controller;
        button.onclick = async () => {
            if (pending || disposed) return;
            pending = true; button.disabled = true; output.replaceChildren();
            status.textContent = 'Анализ и проверка…'; controller = new AbortController();
            try {
                const response = await TraceReqAuth.fetch(`/api/projects/${projectId}/requirements/${requirementId}/revisions/${revisionId}/analysis`, {method:'POST', signal:controller.signal, ...git?.requestOptions()});
                const report = await response.json();
                if (disposed) return;
                if (!response.ok) throw new Error(report.error || 'Не удалось выполнить анализ.');
                node('h3', `Анализ требования #${requirementId} · редакция ID ${revisionId}`, output);
                render(report, output, projectId);
                window.AnalysisGit?.render(report, output);
                status.textContent = 'Проверка завершена.';
            } catch (error) {
                if (!disposed) { output.replaceChildren(); status.textContent = error.message; button.textContent = 'Повторить анализ ИИ'; }
            } finally {
                pending = false; if (!disposed) button.disabled = false;
            }
        };
        return () => { disposed = true; controller?.abort(); if (disposePreview) disposePreview(); host.replaceChildren(); };
    }
    return {mount};
})();
