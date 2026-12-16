const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {Element, find, walk} = require('./dom.cjs');
function setup() {
    const calls=[], root=new Element('section'); let resolve;
    const ctx=vm.createContext({window:{CURRENT_PROJECT_ID:3}, AbortController,
        document:{createElement:tag=>new Element(tag)}, TraceReqAuth:{fetch:(url,options)=>{
            calls.push({url,options}); return new Promise(done=>{resolve=done;});
        }}});
    vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/requirement-analysis.js'),'utf8'),ctx);
    const dispose=ctx.window.RequirementAnalysis.mount(root,10,100);
    return {root,calls,dispose,respond:(data,ok=true)=>resolve({ok,json:async()=>data})};
}
const report=()=>({assessments:[{criterion:'atomicity',status:'potential_problem',explanation:'<script>unsafe</script>',recommendation:'Уточнить',quotes:[{requirement_id:10,revision_id:100,field:'description',text:'<b>цитата</b>'}]}],relations:[],suggested_text:'Ручная правка'});

test('analysis starts only on click, suppresses duplicate clicks and renders text without applying it',async()=>{
    const e=setup();assert.equal(e.calls.length,0);
    const button=find(e.root,'button','Анализировать ИИ');
    const pending=button.onclick();await button.onclick();assert.equal(e.calls.length,1);
    assert.equal(e.calls[0].url,'/api/projects/3/requirements/10/revisions/100/analysis');
    assert.equal(e.calls[0].options.method,'POST');
    e.respond(report());await pending;
    assert.ok(find(e.root,'p','<script>unsafe</script>'));
    assert.ok(find(e.root,'blockquote','<b>цитата</b>'));
    const text=find(e.root,'textarea');assert.equal(text.value,'Ручная правка');assert.equal(text.readOnly,true);
    assert.equal(walk(e.root).some(node=>node.tag==='script'),false);
    assert.equal(button.disabled,false);assert.equal(e.calls.length,1);
});
test('citations to both sides of a finding open the exact revisions in separate tabs', async () => {
    const e = setup();
    const pending = find(e.root, 'button', 'Анализировать ИИ').onclick();
    const data = report();
    data.relations.push({
        kind: 'overlap', requirement_id: 12, explanation: 'Совпадает условие',
        quotes: [data.assessments[0].quotes[0], {requirement_id: 12, revision_id: 124, text: 'Условие'}],
    });
    e.respond(data);
    await pending;
    const links = walk(e.root).filter(item => item.tag === 'a');
    assert.deepEqual(links.map(link => link.href), [
        '/project/3/requirements/10?revision=100',
        '/project/3/requirements/10?revision=100',
        '/project/3/requirements/12?revision=124',
    ]);
    for (const link of links) {
        assert.equal(link.target, '_blank');
        assert.equal(link.rel, 'noopener');
        assert.match(link.textContent, /в новой вкладке/);
    }
});
test('changing revision or closing discards report and ignores an in-flight answer',async()=>{
    const e=setup();const pending=find(e.root,'button','Анализировать ИИ').onclick();
    e.dispose();assert.equal(e.calls[0].options.signal.aborted,true);
    e.respond(report());await pending;assert.equal(e.root.children.length,0);
});
test('partial context scope is displayed alongside the result',async()=>{
    const e=setup();const pending=find(e.root,'button','Анализировать ИИ').onclick();
    const data=report();data.context_scope={selected_count:2,eligible_count:100};
    e.respond(data);await pending;
    assert.ok(walk(e.root).some(item=>item.textContent.startsWith('Контекст сравнения: 2 из 100 других')));
});
test('failed analysis can be retried and the previous report is cleared',async()=>{
    const e=setup(),button=find(e.root,'button','Анализировать ИИ');
    let pending=button.onclick();e.respond(report());await pending;assert.ok(find(e.root,'textarea'));
    pending=button.onclick();assert.equal(find(e.root,'textarea'),undefined);
    e.respond({error:'Лимит подписки исчерпан'},false);await pending;
    assert.ok(find(e.root,'p','Лимит подписки исчерпан'));assert.equal(button.disabled,false);
    pending=button.onclick();e.respond(report());await pending;assert.equal(e.calls.length,3);
});
