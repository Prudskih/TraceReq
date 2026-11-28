/* Pure graph operations. Filters never change positions; layout is an explicit bounded operation. */
window.TraceReqGraphModel = (() => {
    function index(data) {
        const nodes=new Map(data.requirements.map(node=>[node.id,node])),adjacent=new Map([...nodes.keys()].map(id=>[id,new Set()]));
        const links=data.links.filter(link=>nodes.has(link.source_requirement_id)&&nodes.has(link.target_requirement_id));
        for(const link of links){adjacent.get(link.source_requirement_id).add(link.target_requirement_id);adjacent.get(link.target_requirement_id).add(link.source_requirement_id);}
        const ids=[...nodes.keys()],indices=new Map(ids.map((id,index)=>[id,index]));
        return {nodes,links,adjacent,ids,edgeIndices:links.map(link=>[indices.get(link.source_requirement_id),indices.get(link.target_requirement_id)])};
    }
    function visible(graph,typeId='',linkTypeId='') {
        const main=new Set([...graph.nodes.values()].filter(node=>!typeId||String(node.requirement_type_id)===String(typeId)).map(node=>node.id));
        const included=new Set(main);
        if(typeId)for(const id of main)for(const neighbor of graph.adjacent.get(id)||[])included.add(neighbor);
        const links=graph.links.filter(link=>included.has(link.source_requirement_id)&&included.has(link.target_requirement_id)&&(!linkTypeId||String(link.link_type_id)===String(linkTypeId)));
        const connected=new Set(links.flatMap(link=>[link.source_requirement_id,link.target_requirement_id]));
        const nodes=[...included].map(id=>({...graph.nodes.get(id),dashed:!!typeId&&!main.has(id),faded:!!typeId&&!main.has(id)||!!linkTypeId&&!connected.has(id)}));
        return {nodes,links};
    }
    function seed(graph,positions,around=null) {
        const added=new Set(),parent=new Map([...graph.nodes.keys()].map(id=>[id,id]));
        function root(id){let current=id;while(parent.get(current)!==current)current=parent.get(current);while(parent.get(id)!==id){const next=parent.get(id);parent.set(id,current);id=next;}return current;}
        for(const link of graph.links){const a=root(link.source_requirement_id),b=root(link.target_requirement_id);if(a!==b)parent.set(b,a);}
        const groups=new Map();for(const id of graph.nodes.keys()){const key=root(id);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(id);}
        let cx=0,cy=0,rowHeight=0;const width=Math.max(1000,Math.sqrt(graph.nodes.size)*230);
        for(const component of [...groups.values()].sort((a,b)=>b.length-a.length)) {
            const ids=[component[0]],seen=new Set(ids);
            for(let index=0;index<ids.length;index++)for(const neighbor of graph.adjacent.get(ids[index])||[])if(!seen.has(neighbor)){seen.add(neighbor);ids.push(neighbor);}
            const radius=Math.max(160,Math.sqrt(ids.length)*110);
            if(cx+radius*2>width&&cx){cx=0;cy+=rowHeight+250;rowHeight=0;}
            const frozen=ids.filter(id=>positions.has(id));
            const center=frozen.length?frozen.reduce((sum,id)=>({x:sum.x+positions.get(id).x/frozen.length,y:sum.y+positions.get(id).y/frozen.length}),{x:0,y:0}):{x:cx+radius,y:cy+radius};
            const columns=Math.ceil(Math.sqrt(ids.length));
            for(let i=0;i<ids.length;i++) {
                const id=ids[i];if(positions.has(id))continue;
                const anchor=around&&positions.get(around),angle=i*2.399963+id*.17,r=200+25*Math.sqrt(i);
                const row=Math.floor(i/columns),column=row%2?columns-1-i%columns:i%columns;
                positions.set(id,anchor?{x:anchor.x+Math.cos(angle)*r,y:anchor.y+Math.sin(angle)*r}:{x:center.x+(column-columns/2)*195+Math.sin(id)*15,y:center.y+(row-columns/2)*135+Math.cos(id)*12});added.add(id);
            }
            cx+=radius*2+250;rowHeight=Math.max(rowHeight,radius*2);
        }
        return added;
    }
    function step(graph,positions,movable=null,cooling=1) {
        const nodes=graph.ids,n=nodes.length,x=new Float64Array(n),y=new Float64Array(n),fx=new Float64Array(n),fy=new Float64Array(n),grid=new Map(),size=300;
        for(let i=0;i<n;i++){
            const p=positions.get(nodes[i]);x[i]=p.x;y[i]=p.y;const gx=Math.floor(p.x/size),gy=Math.floor(p.y/size);
            if(!grid.has(gx))grid.set(gx,new Map());const column=grid.get(gx);if(!column.has(gy))column.set(gy,[]);column.get(gy).push(i);
        }
        for(let i=0;i<n;i++){
            const gx=Math.floor(x[i]/size),gy=Math.floor(y[i]/size);
            for(let cx=gx-1;cx<=gx+1;cx++){
                const column=grid.get(cx);if(!column)continue;
                for(let cy=gy-1;cy<=gy+1;cy++)for(const j of column.get(cy)||[]){
                    if(j<=i)continue;let dx=x[i]-x[j],dy=y[i]-y[j];if(Math.abs(dx)>280||Math.abs(dy)>280)continue;
                    if(dx===0&&dy===0){dx=(i%2?1:-1)*.1;dy=.1;}
                    const distance=Math.sqrt(dx*dx+dy*dy);if(distance>=270)continue;
                    const force=(270-distance)*.04/distance;fx[i]+=dx*force;fy[i]+=dy*force;fx[j]-=dx*force;fy[j]-=dy*force;
                }
            }
        }
        for(const [i,j] of graph.edgeIndices){const dx=x[j]-x[i],dy=y[j]-y[i],distance=Math.max(1,Math.sqrt(dx*dx+dy*dy)),force=Math.max(-10,Math.min(10,(distance-220)*.025))/distance;fx[i]+=dx*force;fy[i]+=dy*force;fx[j]-=dx*force;fy[j]-=dy*force;}
        let movement=0;
        for(let i=0;i<n;i++){if(movable&&!movable.has(nodes[i]))continue;const p=positions.get(nodes[i]),dx=Math.max(-14,Math.min(14,fx[i]))*cooling,dy=Math.max(-14,Math.min(14,fy[i]))*cooling;p.x+=dx;p.y+=dy;movement+=Math.abs(dx)+Math.abs(dy);}
        return movement;
    }
    return {index,visible,seed,step};
})();
