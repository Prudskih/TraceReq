const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');
const {Element, find, walk} = require('./dom.cjs');

function setup() {
    const host = new Element('section');
    const calls = [];
    const ctx = vm.createContext({
        window: {location: {origin: 'https://local.example'}}, URL, AbortController,
        document: {createElement: tag => new Element(tag)},
        TraceReqAuth: {fetch: (url, options) => new Promise(resolve => calls.push({url, options, resolve}))},
    });
    const load = name => vm.runInContext(readFileSync(path.join(
        __dirname, '../../src/tracereq/web/static/js/' + name + '.js'
    ), 'utf8'), ctx);
    load('requirement-versions');
    ctx.RequirementVersions = ctx.window.RequirementVersions;
    load('analysis-preview');
    const dispose = ctx.window.AnalysisPreview.mount(host, 7, 1, 10);
    return {host, calls, dispose, button: find(host,'button')};
}

function preview() {
    const source = id => ({requirement_id:id, revision_id:id*10, title:'<b>Title</b>', description:'Текст '+id});
    const candidate = (id, excluded_by) => ({...source(id), excluded_by, reasons:['Совпадение в описании']});
    return {
        target:source(1), context:[source(2)],
        scope:{matching_count:4, selected_count:1, eligible_count:7, selection_limit:1, source_byte_limit:2000},
        candidates:[candidate(2,null),candidate(3,'source_bytes'),candidate(4,'request_bytes'),candidate(5,'source_count')],
    };
}

test('preview uses saved settings, exact links, safe text and all exclusion reasons', async () => {
    const {host, calls, button} = setup();
    assert.equal(calls.length, 0);
    const pending = button.onclick();
    await button.onclick();
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url,'/api/projects/7/requirements/1/revisions/10/analysis-preview');
    assert.equal(calls[0].options.body,undefined);
    calls[0].resolve({ok:true,json:async()=>preview()});
    await pending;
    assert.ok(find(host,'p','Текст 2'));
    assert.equal(find(host,'p','Текст 3'),undefined);
    assert.equal(find(host,'b'),undefined);
    assert.equal(find(host,'a','#2 · <b>Title</b> · редакция ID 20').href,
        'https://local.example/project/7/requirements/2?revision=20');
    assert.equal(walk(host).filter(item=>item.tag==='strong' && item.textContent).length,3);
});

test('preview may be retried and an old response cannot repopulate a closed card', async () => {
    const {host, calls, button, dispose} = setup();
    const first = button.onclick();
    calls[0].resolve({ok:false, json:async()=>({error:'Недостаточно места'})});
    await first;
    assert.ok(find(host,'p','Недостаточно места'));
    const second = button.onclick();
    dispose();
    assert.equal(calls[1].options.signal.aborted,true);
    calls[1].resolve({ok:true, json:async()=>preview()});
    await second;
    assert.equal(find(host,'a'),undefined);
});

test('an empty selection still lists all excluded candidates in groups of 25', async () => {
    const {host, calls, button} = setup();
    const data = preview();
    const excluded = data.candidates[1];
    data.context = [];
    Object.assign(data.scope, {eligible_count: 26, matching_count: 26, selected_count: 0});
    data.candidates = Array.from({length: 26}, (_, i) => ({
        ...excluded, requirement_id: i + 2, revision_id: (i + 2) * 10,
    }));
    const pending = button.onclick();
    calls[0].resolve({ok: true, json: async () => data});
    await pending;
    const more = find(host, 'button', 'Показать ещё');
    assert.ok(find(host, 'summary', 'Не вошли в запрос (26)'));
    assert.equal(walk(host).filter(item => item.tag === 'li').length, 25);
    assert.equal(more.hidden, false);
    more.onclick();
    assert.equal(walk(host).filter(item => item.tag === 'li').length, 26);
    assert.equal(more.hidden, true);
});
