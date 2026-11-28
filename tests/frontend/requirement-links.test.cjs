const assert=require('node:assert/strict');
const {test}=require('node:test');
const vm=require('node:vm');
const {readFileSync}=require('node:fs');
const path=require('node:path');
const {Element,find,field,Option}=require('./dom.cjs');
function setup(links=[]) {
    const req={id:1,title:'Текущее',outgoing_links:links,incoming_links:[]},target={id:2,title:'Связанное'},root=new Element('section'),writes=[];
    const types=[{id:4,name:'Уточняет',is_symmetric:false,is_active:true},{id:5,name:'Совместно с',is_symmetric:true,is_active:true},{id:6,name:'Отключённый',is_active:false}];
    const ctx=vm.createContext({window:{CURRENT_PROJECT_ID:3,CURRENT_PROJECT_PERMISSIONS:['manage_links'],confirm:()=>true},document:{createElement:tag=>new Element(tag)},Option,URLSearchParams,setTimeout,clearTimeout,
        TraceReqAuth:{fetch:async(url,options)=>{if(options){writes.push(JSON.parse(options.body));return{ok:true,json:async()=>({id:20})};}return{ok:true,headers:{get:()=>2},json:async()=>url.includes('catalogs')?types:url.includes('/requirements?')?[req,target]:url.endsWith('/2')?target:req};}}});
    vm.runInContext(readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/requirement-links.js'),'utf8'),ctx);
    return{root,req,writes,api:ctx.window.RequirementLinks};
}
test('directed reverse slot is free; symmetric type or existing symmetric link occupies both',()=>{
    const {api}=setup(),directed={id:10,source_requirement_id:1,target_requirement_id:2,is_symmetric:false};
    assert.equal(api.occupied([directed],2,1,false),undefined);
    assert.equal(api.occupied([directed],2,1,true).id,10);
    assert.equal(api.occupied([{...directed,is_symmetric:true}],2,1,false).id,10);
});
test('inline form excludes inactive types, blocks occupied slot, and sends flipped endpoints',async()=>{
    const link={id:10,source_requirement_id:1,target_requirement_id:2,is_symmetric:false,link_type:'Прежний тип',link_type_id:3};
    const env=setup([link]);let changed=0;await env.api.mount(env.root,env.req,{onOpen:()=>{},onChanged:()=>{changed++;},onEditor:()=>{}});
    await find(env.root,'button','Добавить связь').onclick();
    const target=field(env.root,'Связанное требование *'),type=field(env.root,'Тип связи *');
    assert.equal(type.options.some(option=>option.value==='6'),false);
    target.value='2';target.onchange();type.value='4';type.onchange();
    assert.equal(find(env.root,'button','Создать связь').disabled,true);
    find(env.root,'button','Сменить направление').onclick();
    assert.equal(find(env.root,'button','Создать связь').disabled,false);
    await find(env.root,'form').onsubmit({preventDefault(){}});
    assert.deepEqual(env.writes,[{source_id:2,target_id:1,link_type_id:4}]);assert.equal(changed,1);
});
test('symmetric form hides direction change and uses selected project type',async()=>{
    const env=setup();await env.api.mount(env.root,env.req,{onOpen:()=>{},onChanged:()=>{},onEditor:()=>{}});
    await find(env.root,'button','Добавить связь').onclick();
    const target=field(env.root,'Связанное требование *'),type=field(env.root,'Тип связи *');
    target.value='2';target.onchange();type.value='5';type.onchange();
    assert.equal(find(env.root,'button','Сменить направление').hidden,true);
    await find(env.root,'form').onsubmit({preventDefault(){}});
    assert.deepEqual(env.writes,[{source_id:1,target_id:2,link_type_id:5}]);
});
