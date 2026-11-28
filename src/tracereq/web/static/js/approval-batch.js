/* Предварительный просмотр не изменяет данные. Отправляются только показанные раунды. */
window.ApprovalBatch = (() => {
    const selected = new Set();
    const labels = {approve:'Утвердить',return:'Вернуть на доработку',reject:'Отклонить'};
    let panel, activeDialog = null;
    const node = (tag,text,parent,cls) => { const el=document.createElement(tag); if(text!==undefined) el.textContent=text; if(cls) el.className=cls; parent?.append(el); return el; };
    const can = () => (window.CURRENT_PROJECT_PERMISSIONS || []).includes('decide_approval');
    async function request(path, data) {
        const response = await TraceReqAuth.fetch(`/api/projects/${window.CURRENT_PROJECT_ID}/approval-decisions${path}`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
        const value=await response.json(); if(!response.ok) throw new Error(value.error || 'Не удалось сохранить пакетное решение.'); return value;
    }
    function button(text,parent,run,primary=false) {
        const el=node('button',text,parent,primary?'btn btn-primary':'btn btn-secondary'); el.type='button'; el.onclick=run; return el;
    }
    function approverNames(people) { const names=people.slice(0,3).map(user=>user.username).join(', '); return names+(people.length>3?'…':''); }
    function renderPreview(parent, preview) {
        parent.replaceChildren();
        const table=node('table',undefined,parent,'trq-table trq-batch-table'); table.setAttribute('aria-label','Выбранные требования и согласующие');
        const head=node('tr',undefined,node('thead',undefined,table));
        ['ID','Название','Редакция','Согласующие','Режим','Проверка'].forEach(text=>node('th',text,head));
        const body=node('tbody',undefined,table);
        for(const item of preview.items) {
            const row=node('tr',undefined,body); if(item.problem) row.className='trq-batch-invalid';
            node('td',`#${item.requirement_id}`,row); node('td',item.title,row);
            node('td',item.round?`#${item.revision_number} · ID ${item.round.revision_id}`:'—',row);
            node('td',approverNames(item.round?.approvers || []) || '—',row);
            node('td',item.round?(item.round.mode==='all'?'Все':'Один'):'—',row);
            node('td',item.problem || 'Готово',row);
        }
        if(preview.compatible) {
            node('p',`Режим: ${preview.mode==='all'?'Все':'Один'}`,parent,'trq-batch-summary');
            node('p',`Общие согласующие: ${preview.approvers.map(user=>user.username).join(', ')}`,parent,'trq-batch-summary');
        } else node('p','Пакет несовместим. Проверьте отмеченные требования.',parent,'error-text');
    }
    async function mount(root, ids, {onSuccess=()=>{},onClose}={}) {
        let preview=null, saving=false, loading=false, generation=0, completed=false;
        const count=node('p',`Выбрано: ${ids.length}`,root,'trq-batch-count');
        const previewRoot=node('div',undefined,root,'trq-batch-preview');
        const status=node('p','',root,'error-text'); status.setAttribute('role','status');
        const refresh=button('Обновить проверку',root,()=>load());
        const form=node('form',undefined,root,'trq-batch-form');
        const decisionLabel=node('label','Решение',form,'field');
        const choice=node('select',undefined,decisionLabel); choice.required=true;
        choice.add(new Option('Выберите решение','')); Object.entries(labels).forEach(([key,text])=>choice.add(new Option(text,key)));
        const commentLabel=node('label','Комментарий',form,'field');
        const comment=node('textarea',undefined,commentLabel); comment.rows=4;
        const footer=node('div',undefined,form,'trq-form-actions');
        const submit=node('button','Утвердить',footer,'btn btn-primary'); submit.type='submit'; submit.disabled=true;
        const cancel=onClose?button('Отмена',footer,()=>{ if(!saving) onClose(); }):null;
        function update() {
            submit.textContent=labels[choice.value] || 'Утвердить';
            submit.hidden=!choice.value;
            submit.disabled=!preview?.compatible || saving || loading || completed || !choice.value;
            comment.required=choice.value==='return'||choice.value==='reject';
            choice.disabled=saving || completed; comment.disabled=saving || completed;
            refresh.disabled=saving || loading || completed; if(cancel) cancel.disabled=saving;
        }
        choice.onchange=update;
        async function load() {
            if(saving || completed) return;
            const version=++generation; loading=true; preview=null; status.textContent=''; update(); previewRoot.textContent='Проверка выбранных требований…';
            try { const data=await request('/preview',{requirement_ids:ids}); if(version!==generation) return; preview=data; renderPreview(previewRoot,data); }
            catch(error) { if(version===generation) { status.textContent=error.message; previewRoot.replaceChildren(); } }
            finally { if(version===generation) { loading=false; update(); } }
        }
        form.onsubmit=async event=>{
            event.preventDefault(); if(!preview?.compatible || saving || loading || completed || !choice.value || !form.reportValidity()) return;
            if(choice.value!=='approve' && !comment.value.trim()) { status.textContent='Укажите причину решения.'; return; }
            saving=true; status.textContent=''; update();
            try {
                await request('',{round_ids:preview.items.map(item=>item.round.id),action:choice.value,comment:comment.value});
                completed=true; status.className='trq-success'; status.textContent='Пакетное решение сохранено.'; count.textContent=`Обработано: ${ids.length}`;
                saving=false; update();
                await onSuccess();
            } catch(error) { status.textContent=error.message; }
            finally { saving=false; update(); }
        };
        update();
        if(ids.length) await load(); else { status.textContent='Требования не выбраны. Вернитесь к списку и отметьте требования.'; refresh.disabled=true; }
        return {isSaving:()=>saving};
    }
    function updateCount() { if(panel) { panel.hidden=!selected.size; panel.querySelector('[data-batch-count]').textContent=`Выбрано: ${selected.size}`; } }
    function selectionControl(req,parent) {
        if(!can()) return;
        const label=node('label'); label.className='approval-selection';
        const checkbox=node('input',undefined,label); checkbox.type='checkbox'; checkbox.checked=selected.has(req.id); checkbox.setAttribute('aria-label',`Выбрать требование #${req.id}`);
        label.onclick=event=>event.stopPropagation();
        checkbox.onchange=()=>{ checkbox.checked?selected.add(req.id):selected.delete(req.id); updateCount(); }; parent.prepend(label);
    }
    async function openDialog() {
        if(activeDialog || !selected.size || !await RequirementWorkspace.canLeave()) return;
        const ids=[...selected]; const dialog=node('dialog',undefined,document.body,'trq-batch-dialog'); activeDialog=dialog;
        const header=node('header',undefined,dialog,'trq-batch-header'); node('h2','Пакетное решение',header);
        const page=node('a','Открыть страницу',header); page.href=`/project/${window.CURRENT_PROJECT_ID}/approval-decisions?requirements=${ids.join(',')}`;
        const content=node('div',undefined,dialog);
        let editor=null;
        const close=()=>{ if(editor?.isSaving()) return; dialog.close(); dialog.remove(); activeDialog=null; };
        dialog.addEventListener('cancel',event=>{event.preventDefault();close();}); dialog.showModal();
        editor=await mount(content,ids,{onClose:close,onSuccess:async()=>{ids.forEach(id=>selected.delete(id));updateCount(); await loadRequirements(); await RequirementWorkspace.refresh(ids); close();}});
    }
    document.addEventListener('DOMContentLoaded',()=>{
        if(!can()) return;
        if(window.BATCH_DECISION_PAGE) {
            const raw=new URLSearchParams(window.location.search).get('requirements') || '';
            const ids=[...new Set(raw.split(',').filter(value=>/^[1-9]\d*$/.test(value)).map(Number).filter(Number.isSafeInteger))];
            mount(document.getElementById('batchDecisionPage'),ids); return;
        }
        if(window.FULL_REQUIREMENT_PAGE) return;
        panel=node('section'); panel.className='trq-batch-toolbar'; panel.setAttribute('aria-label','Пакетные действия');
        document.getElementById('requirementsGrid').parentNode.before(panel);
        const count=node('strong','',panel); count.setAttribute('data-batch-count','');
        button('Принять решение',panel,openDialog,true);
        button('Снять выбор',panel,async()=>{selected.clear();updateCount();await loadRequirements();}); updateCount();
    });
    return {selectionControl,approverNames,mount,renderPreview};
})();
