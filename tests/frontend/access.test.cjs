const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {Element, walk, find} = require('./dom.cjs');

class Node extends Element {
  append(...children) { for (const child of children) { this.children.push(child); child.parentNode = this; } }
  get firstChild() { return this.children[0]; }
  addEventListener(event, handler) { this[`on${event}`] = handler; }
  showModal() { this.open = true; }
  close() { this.open = false; }
}
const tick = () => new Promise(resolve => setImmediate(resolve));
async function setup(admin = true) {
  const ids = Object.fromEntries(['membersList', 'accessSearch', 'accessError', 'accessDialog', 'accessRetry', 'accessPaging', 'addMember'].map(id => [id, new Node('div')]));
  const records = Array.from({length: 28}, (_, index) => ({user: {id: index + 1, username: `user-${index + 1}`}, roles: []}));
  records[0].roles = ['analyst', 'product_owner'];
  let fail = false, hold;
  const writes = [];
  const document = {getElementById: id => ids[id], createElement: tag => new Node(tag), createTextNode: text => new Node('#text'), body: {dataset: {currentUser: '999'}}};
  const window = {ACCESS_PROJECT_ID: 7, CAN_ASSIGN_ROLES: admin, PROJECT_ROLE_OPTIONS: [{value: 'analyst', label: 'Аналитик'}, {value: 'product_owner', label: 'Владелец продукта'}], confirm: () => false, addEventListener() {}, location: {assign() {}, pathname: '/project/7/members'}};
  const ctx = vm.createContext({window, document, TraceReqAuth: {protectDraft() {}, fetch: async (url, options) => {
    if (options.method !== 'GET') {
      writes.push({url, body: options.body && JSON.parse(options.body), method: options.method});
      if (hold) await hold;
      return {ok: !fail, json: async () => fail ? {error: 'Нет доступа'} : {}};
    }
    return {ok: true, json: async () => url.endsWith('/member-candidates') ? [...records.map(item => item.user), {id: 40, username: 'candidate'}] : records};
  }}});
  vm.runInContext(readFileSync(path.join(__dirname, '../../src/tracereq/web/static/js/access.js'), 'utf8'), ctx);
  await tick();
  return {ids, writes, setFail: value => { fail = value; }, setHold: value => { hold = value; }};
}

test('participants paginate, search and require an explicit remove confirmation', async () => {
  const {ids, writes} = await setup();
  assert.equal(walk(ids.membersList).filter(node => node.tag === 'tbody')[0].children.length, 25);
  find(ids.accessPaging, 'button', 'Далее').onclick();
  assert.equal(walk(ids.membersList).filter(node => node.tag === 'tbody')[0].children.length, 3);
  ids.accessSearch.value = 'USER-28'; ids.accessSearch.oninput();
  assert.equal(walk(ids.membersList).filter(node => node.tag === 'tbody')[0].children.length, 1);
  find(ids.membersList, 'button', 'Исключить из проекта').onclick();
  assert.equal(writes.length, 0);
  assert.ok(walk(ids.accessDialog).some(node => node.textContent.includes('user-28')));
  find(ids.accessDialog, 'button', 'Отмена').onclick();
  assert.equal(ids.accessDialog.open, false);
});

test('role save blocks duplicate requests and retains the draft on denial', async () => {
  const env = await setup();
  find(env.ids.membersList, 'button', 'Изменить роли').onclick();
  const checks = env.ids.accessDialog.querySelectorAll('input');
  assert.deepEqual(checks.map(node => node.checked), [true, true]);
  checks[0].checked = false;
  env.setFail(true);
  let release;
  env.setHold(new Promise(resolve => { release = resolve; }));
  const form = find(env.ids.accessDialog, 'form');
  const pending = form.onsubmit({preventDefault() {}});
  await form.onsubmit({preventDefault() {}});
  assert.equal(env.writes.length, 1);
  release(); await pending;
  assert.deepEqual(env.writes[0].body.roles, ['product_owner']);
  assert.equal(checks[0].checked, false);
  assert.equal(env.ids.accessDialog.open, true);
  assert.ok(walk(env.ids.accessDialog).some(node => node.textContent === 'Нет доступа'));
  find(env.ids.accessDialog, 'button', 'Отмена').onclick();
  assert.equal(env.ids.accessDialog.open, true); // Declining discard preserves changes.
});

test('owner adds a roleless member and sees no role editing controls', async () => {
  const env = await setup(false);
  assert.equal(find(env.ids.membersList, 'button', 'Изменить роли'), undefined);
  env.ids.addMember.onclick();
  assert.equal(env.ids.accessDialog.querySelectorAll('fieldset').length, 0);
  // The harness uses a plain select; the browser checks the real options/validation.
  find(env.ids.accessDialog, 'select')._value = '40';
  Object.defineProperty(find(env.ids.accessDialog, 'select'), 'value', {value: '40'});
  await find(env.ids.accessDialog, 'form').onsubmit({preventDefault() {}});
  assert.deepEqual(env.writes[0].body, {user_id: 40});
});
