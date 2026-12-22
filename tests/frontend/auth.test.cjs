const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
function setup() {
  const events = {}, button = {disabled:false, addEventListener(event, callback) { this[event] = callback; }};
  const message = {hidden:true}, requests = [], navigations = [];
  let accept = false, ok = true, status = 200, user = 7, now = Date.now();
  const timers = new Map();
  const csrf = {content:'csrf'}, text = {}, login = {};
  const check = {addEventListener(event, callback) { this[event] = callback; }};
  const notice = {isConnected:true,contains:()=>false,dataset:{remaining:'3600',absolute:'43200'}, querySelector:selector=>({
    '[data-session-text]':text, '[data-session-check]':check, '[data-session-login]':login
  }[selector])};
  const window = {location:{href:'http://localhost/',origin:'http://localhost',assign:value=>navigations.push(value)}, confirm:()=>accept,
    addEventListener:(event, callback)=>{events[event]=callback;}};
  const document = {body:{dataset:{currentUser:'7'}},addEventListener:(event, callback)=>{events[event]=callback;}, querySelectorAll:()=>[button],
    querySelector:selector=>selector.startsWith('meta')?csrf:selector==='[data-session-notice]'?notice:selector==='dialog[open]'?null:message};
  const ctx = vm.createContext({window,document,Headers,URL,Date:{now:()=>now},
    setTimeout:(fn,delay)=>{timers.set(delay,fn);return delay;},clearTimeout:id=>timers.delete(id),
    fetch:async(url,options)=>{
      requests.push({url,options});
      return {ok:ok && status===200,status:ok?status:503,
        headers:new Headers({'X-Session-Remaining':'3600','X-Session-Absolute':'43200'}),
        json:async()=>({redirect_url:'/signed-out',id:user,csrf_token:'new-csrf'})};
    }});
  vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/auth.js'),'utf8'),ctx);
  events.DOMContentLoaded();
  return {window,events,button,requests,navigations,message,notice,timers,check,csrf,login,text,
    accept:value=>{accept=value;},ok:value=>{ok=value;},status:value=>{status=value;},
    user:value=>{user=value;}, advance:ms=>{now+=ms;}};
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
test('idle tab warns without keepalive, typing contacts server at most once per minute',async()=>{
  const env=setup();
  env.timers.get(3300000)();
  assert.equal(env.notice.hidden,false);
  assert.equal(env.login.hidden,true);
  assert.equal(env.requests.length,0);
  env.advance(3300000);
  env.events.input({});
  env.events.keydown({});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(env.notice.hidden,true);
  assert.deepEqual(env.requests.map(r=>r.url),['/auth/me']);
});
test('401 keeps draft in place and accepts a new CSRF token only for the original account',async()=>{
  const env=setup();
  env.status(401);
  await assert.rejects(env.window.TraceReqAuth.fetch('/api/projects',{method:'POST'}),/Сеанс завершён/);
  assert.deepEqual(env.navigations,[]);
  assert.equal(env.login.hidden,false);
  assert.equal(env.notice.hidden,false);
  env.status(200);
  env.user(8);
  await env.check.click();
  assert.equal(env.csrf.content,'csrf');
  assert.match(env.text.textContent,/другой/);
  env.user(7);
  await env.check.click();
  assert.equal(env.notice.hidden,true);
  await env.window.TraceReqAuth.fetch('/api/projects',{method:'POST'});
  assert.equal(env.requests.at(-1).options.headers.get('X-CSRF-Token'),'new-csrf');
  assert.equal(env.requests.filter(r=>r.options.method==='POST').length,2);
});
