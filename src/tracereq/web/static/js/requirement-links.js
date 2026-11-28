/* Направление формы и занятость пары используют сохранённую симметрию типа. */
window.RequirementLinks = (() => {
    const node=(tag,text,parent,cls)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;parent?.append(el);return el;};
    const can=()=>window.CURRENT_PROJECT_PERMISSIONS.includes('manage_links');
    const url=path=>`/api/projects/${window.CURRENT_PROJECT_ID}${path}`;
    async function request(path, options) {
        const response=await TraceReqAuth.fetch(url(path),options); const data=await response.json();
        if(!response.ok) {const error=new Error(data.error||'Не удалось выполнить действие со связью.');error.status=response.status;throw error;} return data;
    }
    const uniqueLinks=req=>[...new Map([...req.outgoing_links,...req.incoming_links].map(link=>[link.id,link])).values()];
    function occupied(links,source,target,symmetric) {
        return links.find(link=>{
            const same=link.source_requirement_id===source && link.target_requirement_id===target;
            const reverse=link.source_requirement_id===target && link.target_requirement_id===source;
            return same || (reverse && (symmetric || link.is_symmetric));
        });
    }
    function endpoints(current,target,reversed) {return reversed?{source_id:target,target_id:current}:{source_id:current,target_id:target};}
    async function mount(parent, req, {onOpen,onChanged,onEditor}) {
        parent.replaceChildren(); let current=req, offset=0, selectedTarget=null, reversed=false, types=[], saving=false, loading=false, baseline='', generation=0, editGeneration=0;
        const error=node('p','',parent,'error-text');error.setAttribute('role','status');
        const add=can()?node('button','Добавить связь',parent,'btn btn-secondary'):null;
        const editor=node('section',undefined,parent,'trq-link-editor');editor.hidden=true;
        const listing=node('div',undefined,parent,'trq-relation-list');
        const showError=failure=>{error.textContent=failure.message;};
        function discard() {if(saving)return;++editGeneration;++generation;loading=false;editor.hidden=true;editor.replaceChildren();onEditor?.(null);if(add)add.disabled=false;listing.querySelectorAll('.trq-remove-link').forEach(button=>{button.disabled=false;});}
        async function render(offset=0) {
            listing.replaceChildren(); const links=uniqueLinks(current), page=links.slice(offset,offset+25);
            if(!links.length) {node('p','Связей нет.',listing);return;}
            const ids=[...new Set(page.map(link=>link.source_requirement_id===req.id?link.target_requirement_id:link.source_requirement_id))];
            const neighbors=new Map();
            for(let start=0;start<ids.length;start+=5) (await Promise.all(ids.slice(start,start+5).map(id=>request(`/requirements/${id}`)))).forEach(item=>neighbors.set(item.id,item));
            const groups=new Map();page.forEach(link=>{const key=link.link_type_id||link.link_type;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(link);});
            for(const group of groups.values()) {
                node('h3',group[0].link_type,listing);
                for(const link of group) {
                    const outgoing=link.source_requirement_id===req.id,id=outgoing?link.target_requirement_id:link.source_requirement_id;
                    const row=node('div',undefined,listing,'trq-relation-row');
                    node('span',link.is_symmetric?'↔':outgoing?'→':'←',row);
                    const open=node('button',`#${id} · ${neighbors.get(id)?.title || 'Требование'}`,row,'trq-text-button');open.type='button';open.onclick=()=>onOpen(id);
                    if(can()) {
                        const remove=node('button','Удалить',row,'trq-text-button trq-remove-link');remove.type='button';remove.disabled=!editor.hidden;
                        remove.onclick=()=>confirmDelete(link, row);
                    }
                }
            }
            if(links.length>25) {
                const pager=node('div',undefined,listing,'trq-form-actions');
                const prev=node('button','Назад',pager,'btn btn-secondary');prev.disabled=offset===0;prev.onclick=()=>render(offset-25).catch(showError);
                node('span',`${offset+1}–${offset+page.length} из ${links.length}`,pager);
                const next=node('button','Далее',pager,'btn btn-secondary');next.disabled=offset+25>=links.length;next.onclick=()=>render(offset+25).catch(showError);
            }
        }
        function confirmDelete(link,row) {
            if(row.querySelector('.trq-link-confirm'))return;
            const confirmation=node('div',undefined,row,'trq-link-confirm');
            node('span',`Удалить связь «${link.link_type}»?`,confirmation);
            const yes=node('button','Удалить',confirmation,'btn btn-danger'),no=node('button','Отмена',confirmation,'btn btn-secondary');yes.type=no.type='button';
            no.onclick=()=>confirmation.remove();
            yes.onclick=async()=>{
                yes.disabled=no.disabled=true;
                try {
                    const response=await TraceReqAuth.fetch(`/api/links/${link.id}`,{method:'DELETE'});
                    const value=await response.json();if(!response.ok)throw new Error(value.error||'Не удалось удалить связь.');
                    await onChanged();
                } catch(failure) {showError(failure);yes.disabled=no.disabled=false;}
            };
        }
        async function edit() {
            if(!editor.hidden)return;
            const editorVersion=++editGeneration;
            editor.hidden=false;add.disabled=true;error.textContent='';editor.replaceChildren();offset=0;selectedTarget=null;reversed=false;
            listing.querySelectorAll('.trq-remove-link').forEach(button=>{button.disabled=true;});
            listing.querySelectorAll('.trq-link-confirm').forEach(confirmation=>confirmation.remove());
            node('h3','Добавить связь',editor);
            const form=node('form',undefined,editor);
            const label=(text,tag)=>{const owner=node('label',text,form,'field');return node(tag,undefined,owner);};
            const search=label('Найти требование по ID или названию','input');search.type='search';
            const target=label('Связанное требование *','select');target.required=true;
            const paging=node('div',undefined,form,'trq-form-actions');
            const previous=node('button','Назад',paging,'btn btn-secondary'),next=node('button','Далее',paging,'btn btn-secondary');previous.type=next.type='button';
            const type=label('Тип связи *','select');type.required=true;
            const pair=node('p','Выберите требование и тип связи.',form,'trq-link-pair');
            const flip=node('button','Сменить направление',form,'btn btn-secondary');flip.type='button';
            const conflict=node('p','',form,'error-text');conflict.setAttribute('role','status');
            const footer=node('div',undefined,form,'trq-form-actions');
            const submit=node('button','Создать связь',footer,'btn btn-primary');submit.type='submit';submit.disabled=true;
            const cancel=node('button','Отмена',footer,'btn btn-secondary');cancel.type='button';cancel.onclick=()=>{if(!snapshot() || snapshot()===baseline || window.confirm('Отбросить несохранённую связь?'))discard();};
            const snapshot=()=>JSON.stringify({target:selectedTarget?.id||null,type:type.value,reversed});
            let selectedType=()=>types.find(item=>item.id===Number(type.value));
            const controller={isDirty:()=>snapshot()!==baseline,isSaving:()=>saving||loading,save:()=>save(),discard};
            onEditor?.(controller);
            function update() {
                const entry=selectedType(),symmetric=!!entry?.is_symmetric;
                flip.hidden=symmetric;flip.disabled=saving||!selectedTarget||!entry;
                const payload=endpoints(req.id,selectedTarget?.id,reversed&&!symmetric);
                const start=payload.source_id===req.id?req:selectedTarget,end=payload.target_id===req.id?req:selectedTarget;
                pair.textContent=selectedTarget?`#${start.id} ${start.title} ${symmetric?'↔':'→'} #${end.id} ${end.title}`:'Выберите связанное требование.';
                const existing=selectedTarget&&entry?occupied(uniqueLinks(current),payload.source_id,payload.target_id,symmetric):null;
                conflict.textContent=existing?`Пара уже занята: «${existing.link_type}», #${existing.source_requirement_id} ${existing.is_symmetric?'↔':'→'} #${existing.target_requirement_id}.`:'';
                submit.disabled=saving||loading||!entry||!selectedTarget||!!existing;
            }
            async function load() {
                if(editorVersion!==editGeneration||editor.hidden)return;
                const version=++generation;previous.disabled=next.disabled=true;
                try {
                    const response=await TraceReqAuth.fetch(url('/requirements?'+new URLSearchParams({limit:'25',offset:String(offset),search:search.value.trim()})));
                    const items=await response.json();if(!response.ok)throw new Error(items.error||'Не удалось найти требования.');
                    if(version!==generation||editor.hidden)return;
                    target.replaceChildren(new Option('Выберите требование',''));
                    const combined=new Map(items.filter(item=>item.id!==req.id).map(item=>[item.id,item]));if(selectedTarget)combined.set(selectedTarget.id,selectedTarget);
                    combined.forEach(item=>target.add(new Option(`#${item.id} · ${item.title}`,item.id,false,item.id===selectedTarget?.id)));
                    target.onchange=()=>{selectedTarget=combined.get(Number(target.value))||null;update();};
                    previous.disabled=offset===0;next.disabled=offset+25>=Number(response.headers.get('X-Total-Count'));
                } catch(failure) {if(version===generation)showError(failure);}
            }
            let timer;search.oninput=()=>{clearTimeout(timer);++generation;offset=0;timer=setTimeout(load,250);};
            search.onkeydown=event=>{if(event.key==='Enter'){event.preventDefault();clearTimeout(timer);offset=0;load();}};
            previous.onclick=()=>{offset=Math.max(0,offset-25);load();};next.onclick=()=>{offset+=25;load();};
            type.onchange=update;flip.onclick=()=>{reversed=!reversed;update();};
            async function save() {
                if(saving||loading||submit.disabled||!form.reportValidity())return false;
                const entry=selectedType();saving=true;error.textContent='';form.querySelectorAll('input,select,button').forEach(el=>{el.disabled=true;});
                try {
                    await request('/links',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...endpoints(req.id,selectedTarget.id,reversed&&!entry.is_symmetric),link_type_id:entry.id})});
                    baseline=snapshot();onEditor?.(null);await onChanged();return true;
                } catch(failure) {
                    error.textContent=failure.message;
                    if(failure.status===409) {try{current=await request(`/requirements/${req.id}`);}catch(_){} }
                    return false;
                } finally {saving=false;form.querySelectorAll('input,select,button').forEach(el=>{el.disabled=false;});update();}
            }
            form.onsubmit=event=>{event.preventDefault();return save();};
            baseline=snapshot();loading=true;update();
            try {
                const [catalog, fresh]=await Promise.all([request('/catalogs/link_type'),request(`/requirements/${req.id}`)]);
                if(editorVersion!==editGeneration||editor.hidden)return;
                types=catalog.filter(item=>item.is_active);current=fresh;
                type.replaceChildren(new Option('Выберите тип',''));types.forEach(item=>type.add(new Option(item.name,item.id)));
                await load();
            } catch(failure) {if(editorVersion===editGeneration)showError(failure);}
            finally {if(editorVersion===editGeneration){loading=false;baseline=snapshot();update();}}
        }
        if(add) {add.type='button';add.onclick=edit;}
        await render();
    }
    return {mount,occupied,endpoints};
})();
