const assert=require('node:assert/strict');
const {test}=require('node:test');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {Element,find,walk}=require('./dom.cjs');
function setup(active=100,revision=101){
    const root=new Element('section'),calls=[];let respond;
    const ctx=vm.createContext({window:{CURRENT_PROJECT_ID:3},AbortController,
        document:{createElement:tag=>new Element(tag)},TraceReqAuth:{fetch:(url,options)=>{
            calls.push({url,options});return new Promise(resolve=>{respond=resolve;});
        }}});
    vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/requirement-change-analysis.js'),'utf8'),ctx);
    const dispose=ctx.window.RequirementChangeAnalysis.mount(root,{id:10,active_revision_id:active},revision);
    return {root,calls,dispose,respond:(data,ok=true)=>respond({ok,json:async()=>data})};
}
function report(){return {summary:'<script>unsafe</script>',baseline_revision_id:100,proposed_revision_id:101,
    changes:[{field:'description',explanation:'Изменён формат'}],requirement_impacts:[],
    jira:{connected:true,issues:[{key:'SCRUM-1',summary:'<b>CSV</b>',status:'To Do'}]},
    jira_impacts:[{key:'SCRUM-1',status:'potential_problem',explanation:'Проверьте формат',
        requirement_quotes:[{requirement_id:10,revision_id:100,text:'CSV'}],
        jira_quotes:[{key:'SCRUM-1',field:'summary',text:'CSV'}]}],recommendations:['Уточните совместимость.'],
    context_scope:{selected_count:2,eligible_count:100}};}
test('comparison is manual and suppresses duplicate requests; model text cannot execute or write requirements',async()=>{
    const e=setup();assert.equal(e.calls.length,0);
    const button=find(e.root,'button','Сравнить с действующей');const pending=button.onclick();await button.onclick();
    assert.equal(e.calls.length,1);assert.equal(e.calls[0].url,'/api/projects/3/requirements/10/revisions/101/change-analysis');
    assert.equal(e.calls[0].options.method,'POST');e.respond(report());await pending;
    assert.ok(find(e.root,'p','<script>unsafe</script>'));
    assert.ok(find(e.root,'p','<b>CSV</b> · To Do'));assert.equal(walk(e.root).some(item=>item.tag==='script'),false);
    assert.equal(find(e.root,'a').href,'/project/3/requirements/10?revision=100');
    assert.equal(find(e.root,'a').target,'_blank');
    assert.equal(find(e.root,'a').rel,'noopener');
    assert.match(find(e.root,'a').textContent,/в новой вкладке/);
    assert.ok(find(e.root,'li','Уточните совместимость.'));assert.equal(button.disabled,false);
});
test('missing active revision or selecting the active revision provides no comparison action',()=>{
    for(const e of [setup(null),setup(101)]){assert.equal(e.root.children.length,0);assert.equal(e.calls.length,0);}
});
test('closing or switching revision clears results and ignores late answers',async()=>{
    const e=setup(),pending=find(e.root,'button','Сравнить с действующей').onclick();
    e.dispose();assert.equal(e.calls[0].options.signal.aborted,true);e.respond(report());await pending;
    assert.equal(e.root.children.length,0);
});
test('disconnected Jira is explicit and a failed comparison can be retried',async()=>{
    const e=setup(),button=find(e.root,'button','Сравнить с действующей');
    let pending=button.onclick();e.respond({error:'Проверяющий недоступен'},false);await pending;
    assert.ok(find(e.root,'p','Проверяющий недоступен'));assert.equal(button.disabled,false);
    pending=button.onclick();const data=report();data.jira={connected:false,issues:[]};data.jira_impacts=[];
    e.respond(data);await pending;assert.equal(e.calls.length,2);
    assert.ok(find(e.root,'p','Jira не подключена. Влияние на задачи не оценивалось.'));
});
test('identical revisions show both identifiers and the result without impact sections',async()=>{
    const e=setup(), pending=find(e.root,'button','Сравнить с действующей').onclick();
    e.respond({...report(), summary:'Изменений нет', changes:[]});await pending;
    assert.ok(find(e.root,'h4','Сравнение: действующая редакция #100 → выбранная #101'));
    assert.ok(find(e.root,'p','Изменений нет'));
    assert.ok(!find(e.root,'h4','Влияние на привязанные задачи Jira'));
});
test('limited Jira scope shows the included and total linked task counts',async()=>{
    const e=setup(), pending=find(e.root,'button','Сравнить с действующей').onclick();
    const data=report();data.jira.total_count=3;e.respond(data);await pending;
    assert.ok(find(e.root,'p','В анализ вошло задач Jira: 1 из 3 привязанных.'));
});
