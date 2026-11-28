const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');const path=require('node:path');
const context=vm.createContext({window:{}});vm.runInContext(fs.readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/graph-model.js'),'utf8'),context);const model=context.window.TraceReqGraphModel;
const node=(id,type)=>({id,title:`Node ${id}`,requirement_type_id:type});
const link=(id,a,b,type=1)=>({id,source_requirement_id:a,target_requirement_id:b,link_type_id:type});
test('type filter retains one-hop context only and link filter keeps disconnected nodes faded',()=>{
    const graph=model.index({requirements:[node(1,1),node(2,2),node(3,2),node(4,1)],links:[link(1,1,2),link(2,2,3)]});
    const filtered=model.visible(graph,'1','2');assert.deepEqual([...filtered.nodes.map(item=>item.id)],[1,4,2]);
    assert.equal(filtered.nodes.find(item=>item.id===2).dashed,true);assert.equal(filtered.nodes.find(item=>item.id===1).dashed,false);
    assert.ok(filtered.nodes.every(item=>item.faded));assert.equal(filtered.links.length,0);
    const normal=model.visible(graph,'1','');assert.equal(normal.nodes.find(item=>item.id===1).faded,false);
    assert.equal(normal.nodes.find(item=>item.id===2).faded,true);assert.equal(normal.links.length,1);
});
test('filters do not alter positions and expanding neighbors moves only newly added nodes',()=>{
    let graph=model.index({requirements:[node(1,1),node(2,2)],links:[link(1,1,2)]});const positions=new Map();model.seed(graph,positions);const first=JSON.stringify([...positions]);
    model.visible(graph,'2','');assert.equal(JSON.stringify([...positions]),first);
    graph=model.index({requirements:[node(1,1),node(2,2),node(3,1)],links:[link(1,1,2),link(2,2,3)]});const added=model.seed(graph,positions,2);
    assert.deepEqual([...added],[3]);const old1={...positions.get(1)},old2={...positions.get(2)};
    for(let i=0;i<20;i++)model.step(graph,positions,added);
    assert.deepEqual({...positions.get(1)},old1);assert.deepEqual({...positions.get(2)},old2);
    assert.ok(Number.isFinite(positions.get(3).x));
});
test('large sparse graph can be filtered without producing a dense matrix',()=>{
    const graph=model.index({requirements:Array.from({length:10000},(_,i)=>node(i+1,i%5)),links:Array.from({length:9999},(_,i)=>link(i+1,i+1,i+2))});
    const positions=new Map();model.seed(graph,positions);model.step(graph,positions,null,.5);
    const shown=model.visible(graph,'1','1');assert.ok(shown.nodes.length<10000);assert.equal(positions.size,10000);
    assert.ok([...positions.values()].every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)));
});
