const assert = require('node:assert/strict');
const {test} = require('node:test');
const vm = require('node:vm');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const ctx=vm.createContext({window:{}});
vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/requirement-versions.js'),'utf8'),ctx);
const resolve=ctx.window.RequirementVersions.initialVersion;
const requirement={active_revision_id:200,primary_proposal_id:10};
const proposals=[{id:10},{id:20},{id:30}];
const revisions=[{id:100,proposal_id:10},{id:200,proposal_id:20},{id:300,proposal_id:30}];
test('citation to a historical revision selects its proposal even after another revision was published',()=>{
    assert.equal(resolve(requirement,proposals,revisions,100),'10');
    assert.equal(resolve(requirement,proposals,revisions,'300'),'30');
});
test('citation to the current active revision selects the active version',()=>{
    assert.equal(resolve(requirement,proposals,revisions,200),'active');
});
test('missing citation never silently opens another revision',()=>{
    assert.throws(()=>resolve(requirement,proposals,revisions,999),/редакция.*не найдена/);
    assert.throws(()=>resolve(requirement,[],revisions,100),/Версия.*не найдена/);
});
test('normal opening without an exact revision retains active or primary proposal defaults',()=>{
    assert.equal(resolve(requirement,proposals,revisions),'active');
    assert.equal(resolve({...requirement,active_revision_id:null},proposals,revisions),'10');
});
