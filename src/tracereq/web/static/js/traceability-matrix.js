window.TraceabilityMatrix = (() => {
    const node=(tag,text,parent,cls)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;parent?.append(el);return el;};
    let rowOffset=0,columnOffset=0,generation=0,initialized=false,initializing=null,types=[],linkTypes=[],rowType,columnType,message,area,legend;
    const can=permission=>(window.CURRENT_PROJECT_PERMISSIONS||[]).includes(permission);
    const api=path=>`/api/projects/${window.CURRENT_PROJECT_ID}${path}`;
    async function request(path,options) {const response=await TraceReqAuth.fetch(api(path),options),data=await response.json();if(!response.ok)throw new Error(data.error||'Не удалось загрузить матрицу.');return data;}
    function button(text,parent,run) {const el=node('button',text,parent,'btn btn-secondary');el.type='button';el.onclick=run;return el;}
    function requirementLink(axis, cell) {
        const link = node('a', ` #${axis.id}`, cell, 'trq-text-button');
        link.href = `/project/${window.CURRENT_PROJECT_ID}/requirements/${axis.id}`;
        link.target = '_blank'; link.rel = 'noopener';
        link.setAttribute('aria-label', `Открыть #${axis.id} · ${axis.title} в новой вкладке`);
    }
    function cellLinks(data) {
        const result=new Map();
        for(const link of data.links) {result.set(`${link.source_requirement_id}:${link.target_requirement_id}`,link);if(link.is_symmetric)result.set(`${link.target_requirement_id}:${link.source_requirement_id}`,link);}
        return result;
    }
    function tooltip(link,row,column) {return `${link.link_type} · #${row} ${link.is_symmetric?'↔':'→'} #${column}${link.is_symmetric?' · Симметричная связь':''}`;}
    async function init() {
        const root=document.getElementById('matrixTable');root.replaceChildren();
        const filters=node('div',undefined,root,'trq-trace-controls');
        [types,linkTypes]=await Promise.all([request('/catalogs/requirement_type'),request('/catalogs/link_type')]);
        function filter(label,axis) {const owner=node('label',label,filters,'field'),select=node('select',undefined,owner);select.add(new Option('Все типы',''));types.forEach(type=>select.add(new Option(type.name,type.id)));select.onchange=()=>{if(axis==='row')rowOffset=0;else columnOffset=0;show();};return select;}
        rowType=filter('Тип требований в строках','row');columnType=filter('Тип требований в столбцах','column');
        button('Обновить',filters,show);
        const meta = node('div', undefined, root, 'trq-matrix-meta');
        node('p', 'Требование в строке → требование в столбце', meta);
        legend = node('div', undefined, meta, 'trq-matrix-legend');
        message = node('p', '', meta, 'trq-trace-status');
        message.setAttribute('role', 'status');
        area = node('div', undefined, root);
        initialized = true;
    }
    async function show() {
        const version=++generation;
        try {
            if(!initialized)await(initializing||=(init().catch(error=>{initializing=null;throw error;})));
            if(version!==generation)return;
            message.textContent='Загрузка области…';area.replaceChildren();
            const params=new URLSearchParams({row_offset:rowOffset,column_offset:columnOffset,size:50,group_by_type:'true'});
            if(rowType.value)params.set('row_type_id',rowType.value);if(columnType.value)params.set('column_type_id',columnType.value);
            const data=await request('/matrix/area?'+params);
            if(version!==generation || (typeof currentView!=='undefined'&&currentView!=='matrix'))return;
            if((rowOffset>=data.row_total&&rowOffset>0)||(columnOffset>=data.column_total&&columnOffset>0)) {if(rowOffset>=data.row_total)rowOffset=Math.max(0,Math.ceil(data.row_total/50)-1)*50;if(columnOffset>=data.column_total)columnOffset=Math.max(0,Math.ceil(data.column_total/50)-1)*50;return show();}
            message.textContent=`Строки ${data.rows.length?rowOffset+1:0}–${rowOffset+data.rows.length} из ${data.row_total} · Столбцы ${data.columns.length?columnOffset+1:0}–${columnOffset+data.columns.length} из ${data.column_total}`;
            legend.replaceChildren();const used=new Set(data.links.map(link=>link.link_type_id));
            for (const type of linkTypes.filter(type => type.is_active || used.has(type.id))) {
                const item = node('span', undefined, legend);
                node('strong', type.short_label, item);
                item.append(type.name + (type.is_active ? '' : ' (отключён)'));
            }
            const controls=node('div',undefined,area,'trq-trace-controls');
            const prevRow=button('Строки назад',controls,()=>{rowOffset=Math.max(0,rowOffset-50);show();});prevRow.disabled=!rowOffset;
            const nextRow=button('Строки далее',controls,()=>{rowOffset+=50;show();});nextRow.disabled=rowOffset+data.rows.length>=data.row_total;
            const prevCol=button('Столбцы назад',controls,()=>{columnOffset=Math.max(0,columnOffset-50);show();});prevCol.disabled=!columnOffset;
            const nextCol=button('Столбцы далее',controls,()=>{columnOffset+=50;show();});nextCol.disabled=columnOffset+data.columns.length>=data.column_total;
            prevRow.hidden = nextRow.hidden = data.row_total <= 50;
            prevCol.hidden = nextCol.hidden = data.column_total <= 50;
            controls.hidden = prevRow.hidden && prevCol.hidden;
            if(!data.rows.length||!data.columns.length){node('p','По выбранным осям требований нет.',area);return;}
            const scroll=node('div',undefined,area,'trq-matrix-scroll'),table=node('table',undefined,scroll,'trq-matrix');table.setAttribute('aria-label','Матрица трассировки');
            const head=node('tr',undefined,node('thead',undefined,table)),corner=node('th','Строка → столбец',head);corner.className='trq-matrix-corner';
            const columnHeaders=[],rows=[],cells=[],map=cellLinks(data);
            for(let index=0;index<data.columns.length;index++) {
                const axis=data.columns[index],cell=node('th',undefined,head);cell.scope='col';cell.title=`#${axis.id} · ${axis.title}`;
                const badge=node('span',axis.short_label,cell,'trq-type-badge');if(/^#[0-9a-f]{6}$/i.test(axis.color))badge.style.setProperty('--type-color',axis.color);requirementLink(axis,cell);
                if(index===0||data.columns[index-1].requirement_type_id!==axis.requirement_type_id)cell.classList.add('trq-type-boundary-column');
                columnHeaders.push(cell);
            }
            let highlighted=[];
            function highlight(r,c) {highlighted.forEach(cell=>cell.classList.remove('trq-matrix-highlight'));highlighted=[...cells[r],...cells.map(line=>line[c]),rows[r],columnHeaders[c]];highlighted.forEach(cell=>cell.classList.add('trq-matrix-highlight'));}
            const body=node('tbody',undefined,table);
            for(let r=0;r<data.rows.length;r++) {
                const axis=data.rows[r],tr=node('tr',undefined,body);const rowBoundary=r===0||data.rows[r-1].requirement_type_id!==axis.requirement_type_id;
                if(rowBoundary)tr.classList.add('trq-type-boundary-row');
                const heading=node('th',undefined,tr);heading.scope='row';heading.title=`#${axis.id} · ${axis.title}`;
                const badge=node('span',axis.short_label,heading,'trq-type-badge');if(/^#[0-9a-f]{6}$/i.test(axis.color))badge.style.setProperty('--type-color',axis.color);
                requirementLink(axis,heading);rows.push(heading);cells[r]=[];
                for(let c=0;c<data.columns.length;c++) {
                    const target=data.columns[c],cell=node('td',undefined,tr),link=map.get(`${axis.id}:${target.id}`);cells[r].push(cell);
                    if(c===0||data.columns[c-1].requirement_type_id!==target.requirement_type_id)cell.classList.add('trq-type-boundary-column');
                    if(axis.id===target.id) {cell.textContent='—';cell.classList.add('trq-matrix-diagonal');cell.title='Требование не связывается с самим собой';}
                    else {
                        const control=node('button',link?link.short_label:'',cell,'trq-matrix-cell');control.type='button';control.disabled=!link&&!can('manage_links');
                        control.title=link?tooltip(link,axis.id,target.id):`Создать связь #${axis.id} → #${target.id}`;
                        control.setAttribute('aria-label',control.title);if(link?.is_symmetric)control.textContent+=' ↔';
                        control.onclick=()=>openCell(axis,target,link);
                    }
                    cell.onmouseenter=()=>highlight(r,c);cell.onfocusin=()=>highlight(r,c);
                }
            }
            function clearHighlight() {
                highlighted.forEach(cell => cell.classList.remove('trq-matrix-highlight'));
                highlighted = [];
            }
            table.onmouseleave = clearHighlight;
            table.onfocusout = clearHighlight;
        } catch(error) {if(version===generation){if(message)message.textContent=error.message;else document.getElementById('matrixTable').textContent=error.message;}}
    }
    function openCell(source,target,link) {
        const dialog=node('dialog',undefined,document.body,'trq-unsaved-dialog trq-matrix-dialog');
        dialog.setAttribute('aria-label',link?'Связь требований':'Создать связь');
        node('h2',link?'Связь требований':'Создать связь',dialog);
        node('p',`#${source.id} · ${source.title}`,dialog);const direction=node('p',link?.is_symmetric?'↔':'→',dialog);node('p',`#${target.id} · ${target.title}`,dialog);
        const content=node('div',undefined,dialog);const error=node('p','',dialog,'error-text');error.setAttribute('role','status');const actions=node('div',undefined,dialog,'trq-form-actions');let busy=false;
        const close=()=>{if(!busy){dialog.close();dialog.remove();}};
        if(link) {
            node('p',`${link.link_type}${link.is_symmetric?' · Симметричная связь':''}`,content);
            if(can('manage_links')) {
                const remove=button('Удалить связь',actions,()=>{
                    remove.hidden=true;const confirmation=node('div',undefined,dialog,'trq-form-actions');node('span','Удалить эту связь?',confirmation);
                    const yes=button('Удалить',confirmation,async()=>{
                        busy=true;yes.disabled=true;
                        try {const response=await TraceReqAuth.fetch(`/api/links/${link.id}`,{method:'DELETE'});if(!response.ok){const value=await response.json();throw new Error(value.error||'Не удалось удалить связь.');}busy=false;close();await show();}
                        catch(failure){error.textContent=failure.message;}finally{busy=false;yes.disabled=false;}
                    });button('Отмена',confirmation,()=>{if(!busy){confirmation.remove();remove.hidden=false;}});
                });
            }
        } else if(can('manage_links')) {
            const label=node('label','Тип связи',content,'field'),select=node('select',undefined,label);select.add(new Option('Выберите тип',''));
            linkTypes.filter(type=>type.is_active).forEach(type=>select.add(new Option(type.name+(type.is_symmetric?' ↔':''),type.id)));
            select.onchange=()=>{direction.textContent=linkTypes.find(type=>type.id===Number(select.value))?.is_symmetric?'↔':'→';};
            const create=button('Создать связь',actions,async()=>{
                if(!select.value||busy)return;busy=true;create.disabled=true;select.disabled=true;
                try {await request('/links',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source_id:source.id,target_id:target.id,link_type_id:Number(select.value)})});busy=false;close();await show();}
                catch(failure){error.textContent=failure.message;}finally{busy=false;select.disabled=false;create.disabled=!select.value;}
            });
            create.disabled=true;select.addEventListener('change',()=>{create.disabled=!select.value;});
        }
        button(link?'Закрыть':'Отмена',actions,close);dialog.addEventListener('cancel',event=>{event.preventDefault();close();});dialog.showModal();
    }
    let exporting=false;
    async function exportXlsx() {
        if(exporting||!can('export_matrix'))return;
        const button=document.getElementById('exportMatrixBtn');let status=document.getElementById('matrixExportStatus');
        if(!status){status=node('span','',button.parentNode,'error-text');status.id='matrixExportStatus';status.setAttribute('role','status');}
        exporting=true;button.disabled=true;button.textContent='Подготовка…';status.textContent='';
        try {
            const response=await TraceReqAuth.fetch(api('/export/matrix'));
            if(!response.ok){const value=await response.json();throw new Error(value.error||'Не удалось подготовить XLSX.');}
            const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='requirements_matrix.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
        } catch(error){status.textContent=error.message;}
        finally{exporting=false;button.disabled=false;button.textContent='Экспорт XLSX';}
    }
    return {show,exportXlsx,cellLinks,tooltip};
})();
function displayMatrix(){return TraceabilityMatrix.show();}
