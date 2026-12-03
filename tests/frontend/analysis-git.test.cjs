const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const {Element, find, walk} = require('./dom.cjs');

function setup(data) {
    const root = new Element('section');
    const calls = [];
    const context = vm.createContext({
        window: {},
        AbortController,
        document: {createElement: tag => new Element(tag)},
        TraceReqAuth: {fetch: async (url, options) => {
            calls.push({url, options});
            return {ok: true, json: async () => data[url]};
        }},
    });
    vm.runInContext(readFileSync(path.join(
        __dirname, '../../src/tracereq/web/static/js/analysis-git.js'
    ), 'utf8'), context);
    return {root, calls, api: context.window.AnalysisGit};
}

test('one branch per repository is sent and a skipped repository is omitted', async () => {
    const base = '/api/projects/3/analysis-git';
    const {root, api, calls} = setup({
        [base]: [{id: 1, name: 'Exporter'}, {id: 2, name: 'API'}],
        [`${base}/1/branches`]: {default_branch: 'main', branches: ['main', 'release/10']},
    });
    const selection = api.mount(root, 3);
    assert.equal(calls.length, 0);
    assert.equal(selection.requestOptions().body, undefined);
    const details = find(root, 'details');
    details.open = true;
    await details.ontoggle();
    const [exporter, service] = walk(root).filter(node => node.tag === 'select');
    await find(root, 'button', 'Загрузить ветки').onclick();
    assert.equal(calls[1].url, `${base}/1/branches`);
    exporter.value = 'branch:release/10';
    service.value = 'skip';
    assert.deepEqual(JSON.parse(selection.requestOptions().body), {
        git_branches: [{repository_id: 1, branch: 'release/10'}],
    });
    selection.dispose();
    assert.ok(calls.every(call => call.options.signal.aborted));
});

test('partial Git coverage and generalized risks are rendered as text', () => {
    const {root, api} = setup({});
    api.render({
        git: {
            status: 'used',
            repositories: [
                {name: 'Exporter', branch: 'main', status: 'used', fragment_count: 2},
                {name: 'API', branch: 'release', status: 'unavailable', fragment_count: 0},
            ],
        },
        code_risks: [{kind: 'component_change', explanation: '<b>Проверить экспорт</b>'}],
    }, root);
    assert.ok(find(root, 'li', 'Exporter · main — Фрагментов: 2'));
    assert.ok(find(root, 'li', 'API · release — Git недоступен. Код не учитывался.'));
    assert.ok(find(root, 'p', '<b>Проверить экспорт</b>'));
    assert.equal(find(root, 'b'), undefined);
});
