const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

class Element {
    constructor(tag) { this.tag = tag; this.children = []; this.textContent = ''; this._value = ''; this.options = []; this.multiple = false; }
    append(child) { this.children.push(child); }
    setAttribute(name, value) { this[name] = value; }
    add(option) { this.options.push(option); if (this.options.length === 1 && !this.multiple) option.selected = true; }
    get value() { return this.tag === 'select' ? (this.options.find(option => option.selected)?.value || '') : this._value; }
    set value(value) { if (this.tag === 'select') this.options.forEach(option => { option.selected = option.value === String(value); }); else this._value = value; }
    get selectedOptions() { return this.options.filter(option => option.selected); }
    querySelectorAll(tags) { const all = this.children.flatMap(child => [child, ...child.querySelectorAll(tags)]); return all.filter(child => tags.split(',').map(tag => tag.trim()).includes(child.tag)); }
    focus() {}
    reportValidity() { return true; }
}
function setup(permissions = ['edit_requirement']) {
    const parent = new Element('section'), writes = [], field = label => parent.children[0].children.find(item => item.textContent === label)?.children[0];
    let conflict = false;
    const ctx = vm.createContext({
        window: {CURRENT_PROJECT_ID: 2, CURRENT_USER_ID: 7, CURRENT_PROJECT_PERMISSIONS:permissions},
        document: {createElement:tag => new Element(tag), getElementById:() => ({value:''})},
        Option: function(text, value, defaultSelected, selected) { Object.assign(this, {text, value:String(value), selected:!!selected}); },
        TraceReqAuth: {fetch:async (url, options) => {
            if (options) { writes.push({url, body:JSON.parse(options.body)}); return {ok:!conflict, json:async () => conflict ? {error:'Редакция уже изменена'} : {id:12}}; }
            const entries = url.includes('source-candidates') ? [{user_id:7,username:'Автор'}] : url.includes('roles') ? ['analyst'] : [{id:1,name:'Значение',is_active:true,code:url.endsWith('status')?'DRAFT':'MEDIUM'}];
            return {ok:true, json:async () => entries};
        }},
    });
    vm.runInContext(readFileSync(path.join(__dirname, '../../src/tracereq/web/static/js/requirement-form.js'), 'utf8'), ctx);
    const api = ctx.window.RequirementForm;
    const req = {id:3,active_revision_id:8,creator_role:'external_stakeholder',author_user_id:7};
    const proposal = {id:4,head_revision_id:10,review_state:'draft'};
    const revision = {id:10,base_active_revision_id:8,content:{title:'Сохранённое название',description:'Описание',requirement_type_id:1,status_id:1,priority_id:1,sources:[],legacy_source:'Прежний источник'}};
    return {parent, field, api, req, proposal, revision, writes, setConflict:value=>{conflict=value;}};
}

test('only the selected head can be edited; another branch round does not lock it', () => {
    const {api,req,proposal,revision} = setup();
    assert.equal(api.editReason(req,proposal,revision,[{proposal_id:9,state:'open'}]),'');
    assert.match(api.editReason(req,proposal,{...revision,id:9},[]),/последнюю/);
    assert.match(api.editReason(req,proposal,revision,[{proposal_id:4,state:'open'}]),/зафиксирована/);
    assert.match(api.editReason({...req,active_revision_id:11},proposal,revision,[]),/изменилась/);
    assert.match(api.editReason(req,{...proposal,review_state:'review_rejected'},revision,[]),/отклонено/);
});

test('stakeholder may edit their requirement but not another author requirement', () => {
    const {api,req} = setup(['suggest_requirement']);
    assert.equal(api.canEdit(req),true);
    assert.equal(api.canEdit({...req,author_user_id:9}),false);
    assert.equal(api.canEdit({...req,creator_role:'analyst'}),false);
});

test('conflict keeps entered values and retry sends exact proposal and expected revision', async () => {
    const env = setup(); let saved = 0;
    const editor = await env.api.mount(env.parent,{req:env.req,proposal:env.proposal,revision:env.revision,onSave:()=>{saved++;},onCancel:()=>{}});
    env.field('Название *').value = 'Мой новый текст';
    env.setConflict(true);
    assert.equal(await editor.save(),false);
    assert.equal(editor.isDirty(),true);
    assert.equal(env.field('Название *').value,'Мой новый текст');
    assert.equal(saved,0);
    env.setConflict(false);
    assert.equal(await editor.save(),true);
    assert.equal(saved,1);
    assert.equal(editor.isDirty(),false);
    const {url,body} = env.writes[1];
    assert.equal(url,'/api/projects/2/requirements/3/proposals/4');
    assert.equal(body.expected_revision_id,10);
    assert.equal(body.editor_role,'analyst');
    assert.equal(body.title,'Мой новый текст');
    assert.equal(Object.hasOwn(body,'source_user_ids'),false); // Preserve the legacy source.
});

test('creation in All requirements requires an explicit type and restores transferred draft', async () => {
    const env = setup();
    const editor = await env.api.mount(env.parent,{onSave:()=>{},onCancel:()=>{}});
    assert.equal(editor.values().requirement_type_id,'');
    const transferred = {...editor.values(),title:'Черновик при разворачивании',requirement_type_id:'1'};
    const other = setup();
    const restored = await other.api.mount(other.parent,{draft:transferred,onSave:()=>{},onCancel:()=>{}});
    assert.equal(restored.values().title,transferred.title);
    assert.equal(restored.values().requirement_type_id,'1');
    assert.equal(restored.isDirty(),true);
});
