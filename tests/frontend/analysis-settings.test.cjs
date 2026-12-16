const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const saved = {
    enabled: true, model: 'custom', context_limit: 2, context_max_bytes: 5000,
    glossary: [['возврат средств', 'рефанд']],
};
const limits = {server_limit: 20, server_max_bytes: 100000};

async function setup() {
    const elements = {};
    const calls = [];
    const replies = [{...saved, ...limits}];
    const context = vm.createContext({
        window: {SETTINGS_PROJECT_ID: 7},
        document: {getElementById(id) {
            return elements[id] ??= {addEventListener(type, fn) { this['on' + type] = fn; }};
        }},
        TraceReqAuth: {fetch: async (url, options) => {
            calls.push({url, options});
            const data = replies.shift();
            return {ok: !data.error, json: async () => data};
        }},
    });
    vm.runInContext(readFileSync(path.join(
        __dirname, '../../src/tracereq/web/static/js/analysis-settings.js'
    ), 'utf8'), context);
    await new Promise(resolve => setImmediate(resolve));
    const submit = () => elements.analysisSettingsForm.onsubmit({preventDefault() {}});
    return {elements, calls, replies, submit};
}

test('project settings show server limits and allow clearing all overrides', async () => {
    const {elements, calls, replies, submit} = await setup();
    assert.equal(elements.analysisLimit.max, '20');
    assert.equal(elements.analysisBytes.max, '100000');
    assert.equal(elements.analysisGlossary.value, 'возврат средств = рефанд');
    elements.analysisLimit.value = elements.analysisBytes.value = elements.analysisGlossary.value = '';
    const cleared = {...saved, context_limit: null, context_max_bytes: null, glossary: []};
    replies.push({...cleared, ...limits});
    await submit();
    assert.equal(calls[1].url, '/api/projects/7/analysis-settings');
    assert.equal(calls[1].options.method, 'PUT');
    assert.deepEqual(JSON.parse(calls[1].options.body), cleared);
    assert.equal(elements.analysisLimit.value, '');
    assert.equal(elements.analysisBytes.value, '');
});

test('an invalid term or a failed save keeps the input for retry', async () => {
    const {elements, calls, replies, submit} = await setup();
    elements.analysisGlossary.value = 'ошибка = ';
    await submit();
    assert.equal(calls.length, 1);
    assert.equal(elements.analysisGlossary.value, 'ошибка = ');
    assert.match(elements.analysisSettingsStatus.textContent, /глоссарий/);
    const draft = 'оплата = платёж' + '\n\n' + 'возврат = рефанд';
    elements.analysisGlossary.value = draft;
    replies.push({error: 'Сбой сохранения'});
    await submit();
    assert.equal(elements.analysisSettingsStatus.textContent, 'Сбой сохранения');
    assert.equal(elements.analysisGlossary.value, draft);
    assert.equal(elements.analysisSettingsSave.disabled, false);
    const glossary = [['оплата', 'платёж'], ['возврат', 'рефанд']];
    replies.push({...saved, ...limits, glossary});
    await submit();
    assert.deepEqual(JSON.parse(calls[2].options.body), {...saved, glossary});
    assert.equal(elements.analysisSettingsStatus.textContent, 'Настройки ИИ сохранены.');
});
