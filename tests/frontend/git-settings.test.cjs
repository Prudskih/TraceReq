const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const {Element, find} = require('./dom.cjs');

class SettingsElement extends Element {
    append(child) {
        if (typeof child === 'string') return;
        super.append(child);
    }
}

const base = '/api/projects/1/git-settings';
const example = 'https://git.example.test/team/repo.git';

async function setup(repositories = []) {
    const calls = [];
    const elements = {
        gitSettingsForm: new SettingsElement('form'),
        gitSettingsStatus: new SettingsElement('p'),
        gitSettingsList: new SettingsElement('ul'),
        gitCredentials: new SettingsElement('div'),
        gitCancel: new SettingsElement('button'),
        gitSave: new SettingsElement('button'),
    };
    const inputs = ['gitName', 'gitUrl', 'gitUseToken', 'gitUsername', 'gitToken'];
    for (const id of inputs) elements[id] = new SettingsElement('input');
    elements.gitSettingsForm.reset = () => {
        for (const id of inputs) elements[id].value = '';
        elements.gitUseToken.checked = false;
    };
    elements.gitSettingsForm.reset();
    const context = vm.createContext({
        window: {SETTINGS_PROJECT_ID: 1},
        document: {
            createElement: tag => new SettingsElement(tag),
            getElementById: id => elements[id],
        },
        TraceReqAuth: {fetch: async (url, options) => {
            calls.push({url, options});
            return {ok: true, json: async () => options ? {} : repositories};
        }},
    });
    vm.runInContext(readFileSync(path.join(
        __dirname, '../../src/tracereq/web/static/js/git-settings.js'
    ), 'utf8'), context);
    await new Promise(resolve => setImmediate(resolve));
    return {elements, calls, submit: () => elements.gitSettingsForm.onsubmit({preventDefault() {}})};
}

test('public connection omits credentials even when a password manager fills them', async () => {
    const {elements, calls, submit} = await setup();
    elements.gitName.value = 'Public';
    elements.gitUrl.value = example;
    elements.gitUsername.value = 'autofilled-user';
    elements.gitToken.value = 'autofilled-password';
    await submit();
    const {url, options} = calls.find(call => call.options?.method === 'POST');
    assert.equal(url, base);
    assert.deepEqual(JSON.parse(options.body), {name: 'Public', url: example, username: ''});
});

test('editing a private connection preserves its token until anonymous access is selected', async () => {
    const {elements, calls, submit} = await setup([
        {id: 10, name: 'Private', url: example, username: 'robot', has_token: true},
    ]);
    find(elements.gitSettingsList, 'button', 'Редактировать').onclick();
    assert.equal(elements.gitUseToken.checked, true);
    assert.equal(elements.gitCredentials.hidden, false);
    await submit();
    assert.deepEqual(JSON.parse(calls.find(call => call.options?.method === 'PUT').options.body), {
        name: 'Private', url: example, username: 'robot',
    });

    find(elements.gitSettingsList, 'button', 'Редактировать').onclick();
    elements.gitUseToken.checked = false;
    elements.gitUseToken.onchange();
    assert.equal(elements.gitCredentials.hidden, true);
    assert.equal(elements.gitToken.disabled, true);
    await submit();
    const edits = calls.filter(call => call.options?.method === 'PUT');
    assert.equal(edits[1].url, base + '/10');
    assert.deepEqual(JSON.parse(edits[1].options.body), {
        name: 'Private', url: example, username: '', token: null,
    });
});
