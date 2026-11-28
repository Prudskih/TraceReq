const fs=require('node:fs');const vm=require('node:vm');const path=require('node:path');const {performance}=require('node:perf_hooks');
const context=vm.createContext({window:{}});vm.runInContext(fs.readFileSync(path.join(__dirname,'../src/tracereq/web/static/js/graph-model.js'),'utf8'),context);const model=context.window.TraceReqGraphModel;
const count=Number(process.argv[2]||10000),requirements=Array.from({length:count},(_,i)=>({id:i+1,title:`Requirement ${i+1}`,requirement_type_id:i%5+1}));
const links=[];for(let id=1;id<count;id++){links.push({id:links.length+1,source_requirement_id:id,target_requirement_id:id+1,link_type_id:1});if(id+10<=count)links.push({id:links.length+1,source_requirement_id:id,target_requirement_id:id+10,link_type_id:2});}
const start=performance.now(),graph=model.index({requirements,links}),positions=new Map();model.seed(graph,positions);const seeded=performance.now();
const iterations=count>5000?24:64;
for(let i=0;i<iterations;i++)model.step(graph,positions,null,1-i/80);const laidOut=performance.now();
for(let i=0;i<20;i++)model.visible(graph,'1',i%2?'1':'2');const filtered=performance.now();
const result={nodes:count,links:links.length,iterations,seed_ms:+(seeded-start).toFixed(1),layout_ms:+(laidOut-seeded).toFixed(1),average_filter_ms:+((filtered-laidOut)/20).toFixed(1),finite_positions:[...positions.values()].every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)),runtime:process.version,note:'Node model benchmark; excludes HTTP, canvas rendering and animation-frame yielding.'};
process.stdout.write(JSON.stringify(result,null,2)+'\n');
