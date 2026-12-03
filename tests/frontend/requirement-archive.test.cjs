const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const script = readFileSync(path.join(
    __dirname, '../../src/tracereq/web/static/js/requirement-archive.js'
), 'utf8');
const requirementUrl = '/api/projects/7/requirements/12';

function setup({confirm = () => true, fetch} = {}) {
    const calls = [], navigations = [];
    const error = {hidden: true};
    const row = {dataset: {requirementId: '12'}, querySelectorAll: () => buttons};
    const buttons = ['restore', 'delete'].map(action => ({
        dataset: {archiveAction: action},
        disabled: false,
        closest(selector) { return selector === 'tr' ? row : this; },
    }));
    let click;
    const archive = {
        dataset: {projectId: '7'},
        querySelectorAll: () => [],
        addEventListener(type, listener) { if (type === 'click') click = listener; },
    };
    vm.runInNewContext(script, {
        document: {getElementById: id => id === 'requirementArchive' ? archive : error},
        window: {
            confirm,
            location: {assign: url => navigations.push(url), reload: () => navigations.push('reload')},
            TraceReqAuth: {fetch: async (url, options) => {
                calls.push({url, method: options.method});
                return fetch ? fetch() : {ok: true};
            }},
        },
    });
    return {error, calls, navigations, click: index => click({target: buttons[index]})};
}

test('permanent deletion asks for confirmation before sending the DELETE request', async () => {
    let confirmed = false;
    const archive = setup({confirm: () => confirmed});
    await archive.click(1);
    assert.deepEqual(archive.calls, []);

    confirmed = true;
    await archive.click(1);
    assert.deepEqual(archive.calls, [{url: requirementUrl, method: 'DELETE'}]);
    assert.deepEqual(archive.navigations, ['reload']);
});

test('a failed restore displays the server error and can be retried', async () => {
    let retry = false;
    const archive = setup({fetch: () => retry
        ? {ok: true}
        : {ok: false, json: async () => ({error: 'Ошибка восстановления'})}});
    await archive.click(0);
    assert.equal(archive.error.textContent, 'Ошибка восстановления');
    assert.equal(archive.error.hidden, false);

    retry = true;
    await archive.click(0);
    assert.equal(archive.calls.length, 2);
    assert.deepEqual(archive.calls[1], {url: `${requirementUrl}/restore`, method: 'POST'});
    assert.deepEqual(archive.navigations, ['/project/7/requirements/12']);
});
