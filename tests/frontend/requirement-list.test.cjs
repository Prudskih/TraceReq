const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

// Exercise request coordination with a minimal DOM; this does not verify layout.
function setup() {
    const elements = new Map();
    const element = id => {
        if (!elements.has(id)) elements.set(id, {
            value: '', hidden: true, textContent: '',
            setAttribute(name, value) { this[name] = value; },
        });
        return elements.get(id);
    };
    const requests = [];
    const storage = new Map();
    const context = vm.createContext({
        window: {CURRENT_USER_ID: 7, CURRENT_PROJECT_ID: 9, CURRENT_PROJECT_PERMISSIONS: ['decide_approval']},
        document: {getElementById: element, addEventListener() {}},
        URLSearchParams, console,
        sessionStorage: {setItem: (key, value) => storage.set(key, value)},
        TraceReqAuth: {fetch: url => new Promise((resolve, reject) => requests.push({url, resolve, reject}))},
    });
    vm.runInContext(readFileSync(path.join(__dirname, '../../src/tracereq/web/static/js/main.js'), 'utf8'), context);
    vm.runInContext('renderRequirementTypes = () => {}; renderRequirementPager = () => {}; applyFilters = () => {};', context);
    const run = code => vm.runInContext(code, context);
    const respond = (request, body, total = 1) => request.resolve({ok: true, headers: {get: () => String(total)}, json: async () => body});
    return {element, requests, run, respond, storage};
}

test('page requests preserve filters while type counters span all types', async () => {
    const {element, requests, run, respond, storage} = setup();
    element('filterType').value = '4'; element('filterStatus').value = '8';
    element('requirementSearch').value = '  описание  ';
    run('requirementOffset = 50; requirementPageSize = 50; pendingDecisionsOnly = true');
    const loaded = run('loadRequirements()');
    const page = new URL(requests[0].url, 'http://local');
    const summary = new URL(requests[1].url, 'http://local');
    assert.equal(page.searchParams.get('limit'), '50');
    assert.equal(page.searchParams.get('offset'), '50');
    assert.equal(page.searchParams.get('search'), 'описание');
    assert.equal(page.searchParams.get('requirement_type_id'), '4');
    assert.equal(summary.searchParams.get('requirement_type_id'), null);
    assert.equal(summary.searchParams.get('status_id'), '8');
    assert.equal(summary.searchParams.get('pending_decision'), 'true');
    respond(requests[0], [{id: 3}], 100);
    respond(requests[1], {total: 105, types: {4: 100, 5: 5}, pending_count: 105});
    await loaded;
    assert.equal(run('requirementTotal'), 100);
    assert.equal(element('requirementTotal').textContent, '100');
    assert.equal(element('pendingDecisionCount').textContent, 105);
    assert.equal(JSON.parse([...storage.values()][0]).type, '4');
});

test('late responses and late errors cannot replace a newer search', async () => {
    const {element, requests, run, respond} = setup();
    const oldLoad = run('loadRequirements()');
    element('requirementSearch').value = 'новое';
    const newLoad = run('loadRequirements()');
    respond(requests[2], [{id: 22}]);
    respond(requests[3], {total: 1, types: {2: 1}, pending_count: 0});
    await newLoad;
    requests[0].reject(new Error('старый запрос'));
    respond(requests[1], {});
    await oldLoad;
    assert.equal(run('allRequirements[0].id'), 22);
    assert.equal(element('requirementTotal').textContent, '1');
    assert.equal(element('requirementListError').hidden, true);
});

test('a removed last page reloads the last existing page', async () => {
    const {requests, run, respond} = setup();
    run('requirementOffset = 75');
    const loaded = run('loadRequirements()');
    respond(requests[0], [], 26);
    respond(requests[1], {total: 26, types: {1: 26}, pending_count: 0});
    // Wait until the follow-up fetches are queued.
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(new URL(requests[2].url, 'http://local').searchParams.get('offset'), '25');
    respond(requests[2], [{id: 26}], 26);
    respond(requests[3], {total: 26, types: {1: 26}, pending_count: 0});
    await loaded;
    assert.equal(run('requirementOffset'), 25);
    assert.equal(run('allRequirements[0].id'), 26);
});

test('empty project, no matches and empty decision queue use distinct messages', () => {
    const {run, element} = setup();
    assert.equal(run('emptyListMessage(0)'), 'В проекте пока нет требований.');
    assert.match(run("projectPermissions.add('suggest_requirement'); emptyListMessage(0)"), /первое/);
    assert.match(run('emptyListMessage(1)'), /сбросьте/);
    assert.match(run('pendingDecisionsOnly = true; emptyListMessage(0)'), /решения/);
    element('requirementSearch').value = 'заказ';
    assert.match(run('emptyListMessage(0)'), /запрос/);
});

test('graph and matrix do not overwrite scroll offset and selected row in list', () => {
    const {run, storage} = setup();
    run('window.scrollY = 900; selectedRequirementId = 22; saveRequirementListState()');
    for (const view of ['matrix','mindmap']) {
        run(`currentView = '${view}'; window.scrollY = 0; selectedRequirementId = 7; saveRequirementListState()`);
        const state = JSON.parse([...storage.values()][0]);
        assert.equal(state.scroll, 900);
        assert.equal(state.selectedId, 22);
    }
});
