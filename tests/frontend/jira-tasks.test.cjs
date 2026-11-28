const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {Element, find, walk} = require('./dom.cjs');
function setup(manage = true) {
  let data = {connected:true, issues:[{id:'1',key:'SCRUM-1',url:'https://tracereq.atlassian.net/browse/SCRUM-1',summary:'<Summary>',status:'Done',available:true}]};
  const calls = [], root = new Element('div');
  const ctx = vm.createContext({window:{CURRENT_PROJECT_ID:3,CURRENT_PROJECT_PERMISSIONS:manage?['manage_links']:[]}, document:{createElement:tag=>new Element(tag)},
    TraceReqAuth:{fetch:async(url,options)=>{
      calls.push({url,options});
      if (options?.method==='DELETE') {data={connected:true,issues:[]};return{ok:true,status:204,json:async()=>{throw new Error('204 has no JSON');}};}
      return{ok:true,status:200,json:async()=>data};
    }}});
  vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/jira-tasks.js'),'utf8'),ctx);
  return {api:ctx.window.JiraTasks,root,calls,setData:value=>{data=value;}};
}
test('unavailable Jira renders only saved key and link without old summary/status',async()=>{
  const env=setup(false);
  env.setData({connected:true,issues:[{id:'1',key:'SCRUM-1',url:'https://tracereq.atlassian.net/browse/SCRUM-1',summary:'STALE',status:'Done',available:false}]});
  const initial=env.api.load(1);await env.api.mount(env.root,{id:1},initial);
  assert.equal(env.calls.length,1);
  assert.ok(find(env.root,'span',' Статус: Недоступен'));
  assert.equal(find(env.root,'a','SCRUM-1').href,'https://tracereq.atlassian.net/browse/SCRUM-1');
  assert.equal(walk(env.root).some(item=>item.textContent.includes('STALE')),false);
  assert.equal(find(env.root,'button','Отвязать'),undefined);
  assert.equal(find(env.root,'form'),undefined);
});
test('unlink refreshes visible nodes after mount is moved out of detached container',async()=>{
  const env=setup();let updated;
  await env.api.mount(env.root,{id:1},undefined,data=>{updated=data;});
  const host=new Element('section');host.replaceChildren(...env.root.children);env.root.replaceChildren();
  await find(host,'button','Отвязать').onclick();
  assert.ok(find(host,'p','Привязанных задач нет.'));
  assert.equal(find(host,'a','SCRUM-1'),undefined);
  assert.equal(updated.issues.length,0);
  assert.ok(env.calls.some(call=>call.options?.method==='DELETE'&&call.url.endsWith('/jira/1')));
});
test('refresh shows newly read status and connected empty state permits adding',async()=>{
  const env=setup();await env.api.mount(env.root,{id:1});
  assert.ok(find(env.root,'span',' <Summary> · Done'));
  env.setData({connected:true,issues:[]});
  await find(env.root,'button','Обновить статусы').onclick();
  assert.ok(find(env.root,'form'));
  find(env.root,'input').value='SCRUM-2';
  await find(env.root,'form').onsubmit({preventDefault(){}});
  assert.ok(env.calls.some(call=>call.options?.method==='POST'&&JSON.parse(call.options.body).issue_key==='SCRUM-2'));
});
