window.TraceabilityGraph = (() => {
    const node=(tag,text,parent,cls)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(cls)el.className=cls;parent?.append(el);return el;};
    const model=()=>TraceReqGraphModel;
    async function request(path){const response=await TraceReqAuth.fetch(`/api/projects/${window.CURRENT_PROJECT_ID}${path}`),data=await response.json();if(!response.ok)throw new Error(data.error||'Не удалось загрузить граф.');return data;}
    const button=(text,parent,run)=>{const el=node('button',text,parent,'btn btn-secondary');el.type='button';el.onclick=run;return el;};
    const crop=(value,length)=>value.length>length?value.slice(0,length-1)+'…':value;
    function blend(color,ratio){if(!/^#[0-9a-f]{6}$/i.test(color||''))color='#526f8a';return '#'+[1,3,5].map(offset=>Math.round(255*(1-ratio)+parseInt(color.slice(offset,offset+2),16)*ratio).toString(16).padStart(2,'0')).join('');}
    let local=null;
    async function mount(root,{full=false,requirementId=null}={}) {
        root.replaceChildren();const storageKey=`tracereq:graph:${window.CURRENT_USER_ID}:${window.CURRENT_PROJECT_ID}`,stateKey=storageKey+(full?':full':':local');
        const positions=new Map();let stored={},graph=model().index({requirements:[],links:[]}),shown={nodes:[],links:[]},selected=null,hover=null,hoverEdge=null,frame=false,layoutGeneration=0,loadingGeneration=0,detailGeneration=0;
        let saveTimer=null,visibleAdjacent=new Map(),paths=[];
        let view={x:0,y:0,scale:1},restored=false,width=800,height=600,drag=null,expanded=new Set();
        try{for(const [id,p] of JSON.parse(localStorage.getItem(storageKey)||'[]'))if(Number.isSafeInteger(id)&&Number.isFinite(p.x)&&Number.isFinite(p.y))positions.set(id,p);}catch(_){}
        try{stored=JSON.parse(sessionStorage.getItem(stateKey)||'{}')||{};if(stored.view&&[stored.view.x,stored.view.y,stored.view.scale].every(Number.isFinite)){view=stored.view;view.scale=Math.max(.001,Math.min(4,view.scale));restored=true;}}catch(_){}
        const toolbar=node('div',undefined,root,'trq-graph-toolbar');
        const searchLabel=node('label','Найти требование',toolbar,'field'),search=node('input',undefined,searchLabel);search.type='search';search.placeholder='ID или название';
        const results=node('select',undefined,searchLabel);results.setAttribute('aria-label','Найденное требование');results.hidden=true;
        const typeLabel=node('label','Тип требования',toolbar,'field'),type=node('select',undefined,typeLabel);
        const linkLabel=node('label','Тип связи',toolbar,'field'),linkType=node('select',undefined,linkLabel);
        const controls=node('div',undefined,root,'trq-graph-actions');
        button('−', controls, () => zoom(.8)).setAttribute('aria-label', 'Уменьшить масштаб');
        const scaleLabel = node('span', '100%', controls);
        button('+', controls, () => zoom(1.25)).setAttribute('aria-label', 'Увеличить масштаб');
        button('Вписать граф',controls,fit);const rebuild=button('Перестроить',controls,()=>settle(null,true));
        let fullLink=null;if(!full){fullLink=node('a','Открыть полный граф',controls,'btn btn-secondary');fullLink.href=`/project/${window.CURRENT_PROJECT_ID}/graph`;}
        const status=node('p','Загрузка графа…',root,'trq-trace-status');status.setAttribute('role','status');
        const error=node('p','',root,'error-text');error.setAttribute('role','alert');
        const layout=node('div',undefined,root,'trq-graph-layout'),canvas=node('canvas',undefined,layout,'trq-graph-canvas');canvas.tabIndex=0;canvas.setAttribute('aria-label','Граф связей. Выбрать требование можно через поиск. Масштаб изменяется колёсиком или кнопками.');
        const details=node('aside',undefined,layout,'trq-graph-details');details.hidden=true;
        const ctx=canvas.getContext('2d');
        let typeEntries=[],linkEntries=[];
        function persistPositions(){try{localStorage.setItem(storageKey,JSON.stringify([...positions]));}catch(_){}}
        window.addEventListener('pagehide',persistPositions);
        function save(){try{sessionStorage.setItem(stateKey,JSON.stringify({view,type:type.value,link:linkType.value,selected}));}catch(_){}clearTimeout(saveTimer);saveTimer=setTimeout(persistPositions,400);}
        function schedule(){if(!frame){frame=true;requestAnimationFrame(()=>{frame=false;draw();});}}
        function resize(){const rect=canvas.getBoundingClientRect();if(!rect.width||!rect.height)return;width=rect.width;height=rect.height;const dpr=window.devicePixelRatio||1;canvas.width=Math.round(width*dpr);canvas.height=Math.round(height*dpr);schedule();}
        const observer=new ResizeObserver(resize);observer.observe(canvas);
        function screen(p){return{x:(p.x-view.x)*view.scale+width/2,y:(p.y-view.y)*view.scale+height/2};}
        function world(x,y){return{x:(x-width/2)/view.scale+view.x,y:(y-height/2)/view.scale+view.y};}
        function fit(){if(!shown.nodes.length)return;let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;for(const item of shown.nodes){const p=positions.get(item.id);minX=Math.min(minX,p.x);maxX=Math.max(maxX,p.x);minY=Math.min(minY,p.y);maxY=Math.max(maxY,p.y);}view={x:(minX+maxX)/2,y:(minY+maxY)/2,scale:Math.max(.001,Math.min(1.3,(width-80)/(maxX-minX+180),(height-80)/(maxY-minY+90)))};save();schedule();}
        function zoom(factor,x=width/2,y=height/2){++layoutGeneration;const before=world(x,y);view.scale=Math.max(.001,Math.min(4,view.scale*factor));const after=world(x,y);view.x+=before.x-after.x;view.y+=before.y-after.y;save();schedule();}
        function apply(){++layoutGeneration;hover=null;hoverEdge=null;canvas.title='';shown=model().visible(graph,type.value,linkType.value);visibleAdjacent=model().index({requirements:shown.nodes,links:shown.links}).adjacent;status.textContent=`${full?'Полный':'Локальный'} граф · Требования ${shown.nodes.length} из ${graph.nodes.size} · Связи ${shown.links.length}${type.value||linkType.value?' · Показана часть графа':''}`;save();schedule();}
        type.onchange=apply;linkType.onchange=apply;
        async function settle(movable,fitAfter=false){if(movable&&!movable.size){if(fitAfter)fit();return;}const token=++layoutGeneration;rebuild.disabled=true;let stable=0;try{for(let i=0;i<(graph.nodes.size>5000?24:64);i++){if(token!==layoutGeneration)return;const movement=model().step(graph,positions,movable,1-i/80);schedule();if(movement<.5)stable++;else stable=0;if(stable>3)break;if(i%2===0)await new Promise(resolve=>requestAnimationFrame(resolve));}if(token===layoutGeneration){save();if(fitAfter)fit();}}finally{rebuild.disabled=false;}}
        function merge(data,replace=false,around=null){if(replace){graph=model().index(data);expanded.clear();}else graph=model().index({requirements:[...new Map([...graph.nodes.values(),...data.requirements].map(item=>[item.id,item])).values()],links:[...new Map([...graph.links,...data.links].map(item=>[item.id,item])).values()]});const added=model().seed(graph,positions,around);apply();return added;}
        async function localData(id,replace=false){const token=++loadingGeneration;error.textContent='';try{const data=await request('/graph'+(id?'?requirement_id='+id:''));if(token!==loadingGeneration)return;const added=merge(data,replace,id);const rootId=id||data.requirements[0]?.id;if(rootId)expanded.add(rootId);if(rootId)await choose(rootId);await settle(added,replace&&!restored);}catch(failure){if(token===loadingGeneration)error.textContent=failure.message;}}
        async function choose(id){++layoutGeneration;selected=id;const token=++detailGeneration;hover=null;details.hidden=false;details.replaceChildren();schedule();save();resize();
            const known=graph.nodes.get(id);node('h2',known?`#${id} · ${known.title}`:`#${id}`,details);node('p','Загрузка описания…',details);
            if(fullLink)fullLink.href=`/project/${window.CURRENT_PROJECT_ID}/graph?requirement=${id}`;
            try{const req=await request(`/graph/requirements/${id}`);if(token!==detailGeneration)return;details.replaceChildren();const entry=typeEntries.find(item=>item.id===req.requirement_type_id),badge=node('span',entry?.short_label||req.requirement_type,details,'trq-type-badge');if(/^#[0-9a-f]{6}$/i.test(entry?.color||''))badge.style.setProperty('--type-color',entry.color);node('h2',`#${id} · ${req.title}`,details);node('p',`Статус: ${req.status}`,details,'trq-card-meta');node('p',req.description||'Описание не заполнено.',details,'trq-requirement-description');const link=node('a','Открыть карточку в новой вкладке',details,'btn btn-primary');link.href=`/project/${window.CURRENT_PROJECT_ID}/requirements/${id}`;link.target='_blank';link.rel='noopener';if(!full){const expand=button('Раскрыть связи',details,()=>localData(id));expand.disabled=expanded.has(id);}button('Закрыть описание',details,()=>{details.hidden=true;selected=null;++detailGeneration;save();resize();schedule();});}catch(failure){if(token===detailGeneration)details.textContent=failure.message;}}
        let searchGeneration=0,searchTimer;
        search.oninput=()=>{clearTimeout(searchTimer);const token=++searchGeneration;searchTimer=setTimeout(async()=>{try{const value=search.value.trim();if(!value){results.hidden=true;return;}const items=full?[...graph.nodes.values()].filter(item=>String(item.id)===value.replace(/^#/,'')||item.title.toLocaleLowerCase().includes(value.toLocaleLowerCase())).slice(0,25):await request('/graph/search?search='+encodeURIComponent(value));if(token!==searchGeneration)return;results.replaceChildren(new Option(items.length?'Выберите требование':'Ничего не найдено',''));items.forEach(item=>results.add(new Option(`#${item.id} · ${item.title}`,item.id)));results.hidden=false;}catch(failure){if(token===searchGeneration)error.textContent=failure.message;}},250);};
        results.onchange=async()=>{const id=Number(results.value);if(!id)return;results.hidden=true;type.value='';if(full){apply();await choose(id);const p=positions.get(id);if(p){view.x=p.x;view.y=p.y;view.scale=Math.max(1,view.scale);save();schedule();}}else{restored=false;await localData(id,true);}};
        const hit=(p)=>{for(let i=shown.nodes.length-1;i>=0;i--){const item=shown.nodes[i],at=positions.get(item.id);if(Math.abs(at.x-p.x)<=82&&Math.abs(at.y-p.y)<=29)return item.id;}return null;};
        canvas.onpointerdown=event=>{if(event.button!==0)return;++layoutGeneration;const rect=canvas.getBoundingClientRect(),x=event.clientX-rect.left,y=event.clientY-rect.top;const p=world(x,y),id=hit(p),at=id?positions.get(id):p;drag={id,x,y,dx:at.x-p.x,dy:at.y-p.y,vx:view.x,vy:view.y,moved:false};canvas.setPointerCapture(event.pointerId);};
        canvas.onpointermove=event=>{const rect=canvas.getBoundingClientRect(),x=event.clientX-rect.left,y=event.clientY-rect.top;if(drag){if(Math.hypot(x-drag.x,y-drag.y)>3)drag.moved=true;if(drag.moved&&drag.id){const at=world(x,y);positions.set(drag.id,{x:at.x+drag.dx,y:at.y+drag.dy});}else if(drag.moved){view.x=drag.vx-(x-drag.x)/view.scale;view.y=drag.vy-(y-drag.y)/view.scale;}schedule();return;}const p=world(x,y),id=hit(p),previousEdge=hoverEdge?.id;hoverEdge=null;if(!id)for(const path of paths){let previous=path.start;for(let step=1;step<=5;step++){const t=step/5,u=1-t,at={x:u*u*path.start.x+2*u*t*path.middle.x+t*t*path.end.x,y:u*u*path.start.y+2*u*t*path.middle.y+t*t*path.end.y},dx=at.x-previous.x,dy=at.y-previous.y,along=Math.max(0,Math.min(1,((p.x-previous.x)*dx+(p.y-previous.y)*dy)/(dx*dx+dy*dy||1)));if(Math.hypot(p.x-previous.x-dx*along,p.y-previous.y-dy*along)<7/view.scale){hoverEdge=path.link;break;}previous=at;}if(hoverEdge)break;}if(id!==hover||hoverEdge?.id!==previousEdge){hover=id;canvas.title=id?`#${id} · ${graph.nodes.get(id).title}`:hoverEdge?`${hoverEdge.link_type} · #${hoverEdge.source_requirement_id} ${hoverEdge.is_symmetric?'↔':'→'} #${hoverEdge.target_requirement_id}`:'';schedule();}};
        canvas.onpointerup=event=>{const previous=drag;drag=null;canvas.releasePointerCapture(event.pointerId);save();if(previous&&!previous.moved&&previous.id)choose(previous.id);};canvas.onlostpointercapture=()=>{drag=null;};canvas.onpointerleave=()=>{if(!drag){hover=null;hoverEdge=null;schedule();}};
        canvas.addEventListener('wheel',event=>{event.preventDefault();const rect=canvas.getBoundingClientRect();zoom(event.deltaY<0?1.13:1/1.13,event.clientX-rect.left,event.clientY-rect.top);},{passive:false});
        canvas.onkeydown=event=>{if(['+','=','-'].includes(event.key)){event.preventDefault();zoom(event.key==='-'?.8:1.25);}else if(event.key.startsWith('Arrow')){event.preventDefault();view.x+=(event.key==='ArrowRight'?60:event.key==='ArrowLeft'?-60:0)/view.scale;view.y+=(event.key==='ArrowDown'?60:event.key==='ArrowUp'?-60:0)/view.scale;save();schedule();}};
        function arrow(x,y,dx,dy){const angle=Math.atan2(dy,dx),length=Math.max(8,3/view.scale);ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x-length*Math.cos(angle-.4),y-length*Math.sin(angle-.4));ctx.lineTo(x-length*Math.cos(angle+.4),y-length*Math.sin(angle+.4));ctx.closePath();ctx.fill();}
        function draw(){if(!ctx)return;const dpr=window.devicePixelRatio||1;ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,width,height);scaleLabel.textContent=`${Math.round(view.scale*100)}%`;ctx.translate(width/2,height/2);ctx.scale(view.scale,view.scale);ctx.translate(-view.x,-view.y);
            const neighbors=hover?visibleAdjacent.get(hover)||new Set():null,pairs=new Set(shown.links.map(link=>`${link.source_requirement_id}:${link.target_requirement_id}`));
            paths=[];for(const link of shown.links){const a=positions.get(link.source_requirement_id),b=positions.get(link.target_requirement_id),sa=screen(a),sb=screen(b);if(Math.max(sa.x,sb.x)<-150||Math.min(sa.x,sb.x)>width+150||Math.max(sa.y,sb.y)<-150||Math.min(sa.y,sb.y)>height+150)continue;let dx=b.x-a.x,dy=b.y-a.y;if(!dx&&!dy)continue;const length=Math.hypot(dx,dy),trimA=Math.min(82/Math.max(.001,Math.abs(dx)),29/Math.max(.001,Math.abs(dy))),start={x:a.x+dx*trimA,y:a.y+dy*trimA},end={x:b.x-dx*trimA,y:b.y-dy*trimA};const bend=!link.is_symmetric&&pairs.has(`${link.target_requirement_id}:${link.source_requirement_id}`)?35:0,middle={x:(start.x+end.x)/2-dy/length*bend,y:(start.y+end.y)/2+dx/length*bend};paths.push({link,start,end,middle});const incident=selected===link.source_requirement_id||selected===link.target_requirement_id,highlight=incident||hover===link.source_requirement_id||hover===link.target_requirement_id||hoverEdge?.id===link.id;ctx.globalAlpha=highlight?1:neighbors?.size ? .25 : .4;ctx.strokeStyle=ctx.fillStyle=highlight?'#145fb2':'#606d7e';ctx.lineWidth=(highlight?1.8:.7)/view.scale;ctx.beginPath();ctx.moveTo(start.x,start.y);ctx.quadraticCurveTo(middle.x,middle.y,end.x,end.y);ctx.stroke();arrow(end.x,end.y,end.x-middle.x,end.y-middle.y);if(link.is_symmetric)arrow(start.x,start.y,start.x-middle.x,start.y-middle.y);if(incident||hoverEdge?.id===link.id){ctx.globalAlpha=1;ctx.font=`${12/view.scale}px "Segoe UI", sans-serif`;
                    ctx.textAlign = 'center';
                    const label = crop(link.link_type, 26);
                    const y = middle.y - 4 / view.scale;
                    ctx.strokeStyle = '#f6f8fa';
                    ctx.lineWidth = 4 / view.scale;
                    ctx.strokeText(label, middle.x, y);
                    ctx.fillStyle = '#445164';
                    ctx.fillText(label, middle.x, y);
                }}
            ctx.globalAlpha=1;
            for (const item of shown.nodes) {
                const p = positions.get(item.id), s = screen(p);
                if (s.x < -180 || s.x > width + 180 || s.y < -80 || s.y > height + 80) continue;
                const entry = typeEntries.find(type => type.id === item.requirement_type_id);
                const color = entry?.color || '#606d7e';
                const active = selected === item.id;
                const dim = neighbors && item.id !== hover && !neighbors.has(item.id);
                ctx.globalAlpha = dim ? .48 : 1;
                ctx.fillStyle = blend(color, item.faded ? .018 : .065);
                ctx.strokeStyle = active ? '#145fb2' : blend(color, item.faded ? .24 : .5);
                ctx.lineWidth = (active ? 2 : 1) / view.scale;
                ctx.setLineDash(item.dashed ? [6 / view.scale, 4 / view.scale] : []);
                ctx.beginPath();
                ctx.roundRect(p.x - 82, p.y - 29, 164, 58, 8);
                ctx.fill();
                ctx.stroke();
                ctx.setLineDash([]);
                if (view.scale <= .09) continue;
                ctx.textAlign = 'left';
                ctx.fillStyle = blend(color, item.faded ? .32 : 1);
                ctx.fillRect(p.x - 70, p.y - 12, 8, 8);
                ctx.fillStyle = '#445164';
                ctx.font = '600 12px "Segoe UI", sans-serif';
                ctx.fillText(`${entry?.short_label || item.requirement_type} · #${item.id}`, p.x - 56, p.y - 4, 128);
                if (view.scale > .3) {
                    ctx.fillStyle = '#1b2535';
                    ctx.font = '13px "Segoe UI", sans-serif';
                    ctx.fillText(crop(item.title, 22), p.x - 70, p.y + 16, 140);
                }
            }
            ctx.globalAlpha=1;
        }
        try{[typeEntries,linkEntries]=await Promise.all([request('/catalogs/requirement_type'),request('/catalogs/link_type')]);type.add(new Option('Все типы',''));typeEntries.forEach(entry=>type.add(new Option(entry.name,entry.id)));linkType.add(new Option('Все связи',''));linkEntries.forEach(entry=>linkType.add(new Option(entry.name+(entry.is_active?'':' (отключён)'),entry.id)));type.value=String(stored.type||'');linkType.value=String(stored.link||'');resize();if(full){const data=await request('/graph?full=true'),added=merge(data,true);const id=requirementId||stored.selected;if(id&&graph.nodes.has(Number(id)))await choose(Number(id));await settle(added,!restored);}else await localData(requirementId||stored.selected||null,true);if(!graph.nodes.size)status.textContent='В проекте пока нет требований.';}catch(failure){error.textContent=failure.message;button('Повторить',root,()=>mount(root,{full,requirementId}));}
        return {refresh:()=>full?mount(root,{full,requirementId}):localData(selected,true),stop:()=>{++layoutGeneration;observer.disconnect();}};
    }
    async function show(requirementId=null){if(!local)local=await mount(document.getElementById('mindMapNetwork'),{requirementId});return local;}
    document.addEventListener('DOMContentLoaded',()=>{if(window.FULL_GRAPH_PAGE)mount(document.getElementById('fullGraph'),{full:true,requirementId:Number(new URLSearchParams(window.location.search).get('requirement'))||null});});
    return {mount,show,blend};
})();
