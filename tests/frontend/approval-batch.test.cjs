const assert=require('node:assert/strict');
const {test}=require('node:test');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {Element,walk,find,field,Option}=require('./dom.cjs');
function setup(preview) {
    const root=new Element('section'),posts=[];
    let fail=false;
    const ctx=vm.createContext({window:{CURRENT_PROJECT_ID:3,CURRENT_PROJECT_PERMISSIONS:['decide_approval']},document:{createElement:tag=>new Element(tag),addEventListener(){}},Option,
        TraceReqAuth:{fetch:async(url,options)=>{const data=JSON.parse(options.body);posts.push({url,data});const ok=url.endsWith('/preview')||!fail;return{ok,json:async()=>url.endsWith('/preview')?preview:ok?[]:{error:'Раунд завершён'}};}}});
    vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/approval-batch.js'),'utf8'),ctx);
    return{root,posts,api:ctx.window.ApprovalBatch,setFail:value=>{fail=value;}};
}
const people=[1,2,3,4].map(user_id=>({user_id,username:`Имя ${user_id}`}));
const preview={compatible:true,mode:'all',approvers:people,items:[{requirement_id:7,title:'<script>не HTML</script>',revision_number:2,round:{id:41,revision_id:17,approvers:people,mode:'all'},problem:null}]};
test('rows show at most three names but preserve the full batch and literal titles',async()=>{
    const {root,api}=setup(preview);await api.mount(root,[7]);
    assert.equal(api.approverNames(people.slice(0,3)),'Имя 1, Имя 2, Имя 3');
    assert.equal(api.approverNames(people),'Имя 1, Имя 2, Имя 3…');
    assert.ok(walk(root).some(item=>item.tag==='td'&&item.textContent==='Имя 1, Имя 2, Имя 3…'));
    assert.ok(walk(root).some(item=>item.tag==='td'&&item.textContent===preview.items[0].title));
    assert.equal(preview.approvers.length,4);
});
test('failed decision keeps choice/comment and retries only the displayed round IDs',async()=>{
    const env=setup(preview);let completed=0;await env.api.mount(env.root,[7],{onSuccess:()=>{completed++;}});
    const choice=field(env.root,'Решение'),comment=field(env.root,'Комментарий'),form=find(env.root,'form');
    choice.value='return';choice.onchange();comment.value='Нужно уточнение';env.setFail(true);
    await form.onsubmit({preventDefault(){}});
    assert.equal(choice.value,'return');assert.equal(comment.value,'Нужно уточнение');assert.equal(completed,0);
    assert.equal(find(env.root,'button','Вернуть на доработку').disabled,false);
    env.setFail(false);await form.onsubmit({preventDefault(){}});
    assert.equal(completed,1);
    const writes=env.posts.filter(item=>!item.url.endsWith('/preview'));
    assert.equal(writes.length,2);assert.deepEqual(writes[0].data,{round_ids:[41],action:'return',comment:'Нужно уточнение'});
    assert.deepEqual(writes[1].data,writes[0].data);
    assert.equal(env.posts.filter(item=>item.url.endsWith('/preview')).length,1);
});
test('incompatible packages and missing reasons never send a decision',async()=>{
    const env=setup({...preview,compatible:false});await env.api.mount(env.root,[7]);
    const choice=field(env.root,'Решение');choice.value='approve';choice.onchange();
    await find(env.root,'form').onsubmit({preventDefault(){}});
    assert.equal(env.posts.length,1);
    const valid=setup(preview);await valid.api.mount(valid.root,[7]);field(valid.root,'Решение').value='reject';
    await find(valid.root,'form').onsubmit({preventDefault(){}});assert.equal(valid.posts.length,1);
});
