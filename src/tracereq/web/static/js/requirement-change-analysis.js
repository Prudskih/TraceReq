'use strict';
window.RequirementChangeAnalysis = (() => {
    const fields = {title:'Название',description:'Описание',requirement_type:'Тип',priority:'Приоритет',status:'Статус',sources:'Источники'};
    const statuses = {no_problem:'В переданных данных влияния не найдено',potential_problem:'Потенциальное влияние',insufficient_data:'Недостаточно данных'};
    function node(tag, text, host) { const element=document.createElement(tag); if(text!==undefined)element.textContent=text;host.append(element);return element; }
    function quotes(items, host, projectId) {
        for(const item of items) {
            const quote=node('blockquote',item.text,host);
            const link=node('a',`Требование #${item.requirement_id}, редакция #${item.revision_id} (в новой вкладке)`,quote);
            link.href=`/project/${projectId}/requirements/${item.requirement_id}?revision=${item.revision_id}`;
            link.target='_blank';
            link.rel='noopener';
        }
    }
    function render(report, host, projectId) {
        node('h4',`Сравнение: действующая редакция #${report.baseline_revision_id} → выбранная #${report.proposed_revision_id}`,host);
        if(!report.changes.length)return;
        node('p',report.summary,host);
        const scope=report.context_scope;
        if(scope)node('p',`Контекст влияния: ${scope.selected_count} из ${scope.eligible_count} других действующих требований. Выводы ограничены этой выборкой.`,host);
        node('h4','Что изменилось',host);
        for(const change of report.changes) {node('h5',fields[change.field],host);node('p',change.explanation,host);}
        node('h4','Влияние на требования',host);
        if(!report.requirement_impacts.length)node('p','Нет отобранных требований для оценки влияния.',host);
        for(const impact of report.requirement_impacts) {
            node('h5',`#${impact.requirement_id}: ${statuses[impact.status]}`,host);
            node('p',impact.explanation,host);quotes(impact.quotes,host,projectId);
        }
        node('h4','Влияние на привязанные задачи Jira',host);
        if(!report.jira.connected)node('p','Jira не подключена. Влияние на задачи не оценивалось.',host);
        else if(report.jira.total_count>report.jira.issues.length)node('p',`В анализ вошло задач Jira: ${report.jira.issues.length} из ${report.jira.total_count} привязанных.`,host);
        else if(!report.jira.issues.length)node('p','У требования нет привязанных задач Jira.',host);
        for(const impact of report.jira_impacts) {
            const issue=report.jira.issues.find(item=>item.key===impact.key);
            node('h5',`${impact.key}: ${statuses[impact.status]}`,host);
            node('p',issue?.summary===null?'Название и статус задачи недоступны.':`${issue?.summary || ''} · ${issue?.status || 'Статус недоступен'}`,host);
            node('p',impact.explanation,host);quotes(impact.requirement_quotes,host,projectId);
            for(const quote of impact.jira_quotes)node('blockquote',`${quote.key}: ${quote.text}`,host);
        }
        if(report.recommendations.length) {
            node('h4','Рекомендации для проверки',host);const list=node('ul',undefined,host);
            for(const text of report.recommendations)node('li',text,list);
        }
    }
    function mount(host, requirement, revisionId, git) {
        if(!requirement.active_revision_id || requirement.active_revision_id===revisionId)return ()=>host.replaceChildren();
        const projectId=window.CURRENT_PROJECT_ID;
        const button=node('button','Сравнить с действующей',host);button.type='button';button.className='btn btn-secondary';
        node('p','Оценка влияния изменений на требования, код выбранных веток и привязанные задачи Jira. Для Jira учитываются ключ, название и статус.',host);
        const status=node('p','',host);status.setAttribute('role','status');const output=node('div',undefined,host);
        let disposed=false,pending=false,controller;
        button.onclick=async()=>{
            if(disposed||pending)return;pending=true;button.disabled=true;output.replaceChildren();status.textContent='Сравнение и проверка…';controller=new AbortController();
            try {
                const response=await TraceReqAuth.fetch(`/api/projects/${projectId}/requirements/${requirement.id}/revisions/${revisionId}/change-analysis`,{method:'POST',signal:controller.signal,...git?.requestOptions()});
                const report=await response.json();if(disposed)return;
                if(!response.ok)throw new Error(report.error||'Не удалось сравнить редакции.');
                render(report,output,projectId);
                window.AnalysisGit?.render(report,output);
                status.textContent=report.changes.length?'Проверка завершена.':report.summary;
            }catch(error){if(!disposed){output.replaceChildren();status.textContent=error.message;button.textContent='Повторить сравнение';}}
            finally{pending=false;if(!disposed)button.disabled=false;}
        };
        return ()=>{disposed=true;controller?.abort();host.replaceChildren();};
    }
    return {mount};
})();
