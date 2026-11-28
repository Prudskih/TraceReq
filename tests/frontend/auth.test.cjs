const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
function setup() {
  const events = {}, button = {disabled:false, addEventListener(event, callback) { this[event] = callback; }};
  const message = {hidden:true}, requests = [], navigations = [];
  let accept = false, ok = true;
  const window = {location:{href:'http://localhost/',origin:'http://localhost',assign:value=>navigations.push(value)}, confirm:()=>accept,
    addEventListener:(event, callback)=>{events[event]=callback;}};
  const document = {addEventListener:(event, callback)=>{events[event]=callback;}, querySelectorAll:()=>[button],
    querySelector:selector=>selector.startsWith('meta')?{content:'csrf'}:message};
  const ctx = vm.createContext({window,document,Headers,URL,fetch:async(url,options)=>{requests.push({url,options});return {ok,status:ok?200:503,json:async()=>({redirect_url:'/signed-out'})};}});
  vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/auth.js'),'utf8'),ctx);
  events.DOMContentLoaded();
  return {window,events,button,requests,navigations,message,accept:value=>{accept=value;},ok:value=>{ok=value;}};
}
test('cancelled logout and pending save never revoke the session',async()=>{
  const env=setup();let saving=false;
  env.window.TraceReqAuth.protectDraft(()=>true,()=>saving);
  await env.button.click();assert.equal(env.requests.length,0);
  env.accept(true);saving=true;await env.button.click();assert.equal(env.requests.length,0);
  assert.equal(env.message.hidden,false);
  saving=false;await env.button.click();assert.equal(env.requests.length,1);
  assert.equal(env.requests[0].options.headers.get('X-CSRF-Token'),'csrf');
  assert.deepEqual(env.navigations,['/signed-out']);
  let prevented=false;env.events.beforeunload({preventDefault(){prevented=true;}});
  assert.equal(prevented,false);
});
test('failed logout preserves the dirty guard and allows retry',async()=>{
  const env=setup();env.accept(true);env.ok(false);env.window.TraceReqAuth.protectDraft(()=>true);
  await env.button.click();assert.equal(env.button.disabled,false);assert.deepEqual(env.navigations,[]);
  let prevented=false;env.events.beforeunload({preventDefault(){prevented=true;}});
  assert.equal(prevented,true);assert.equal(env.window.TraceReqAuth.leaving,false);
  env.ok(true);await env.button.click();assert.equal(env.requests.length,2);
});
