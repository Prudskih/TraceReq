const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');const path=require('node:path');const {Element}=require('./dom.cjs');
const context=vm.createContext({window:{},document:{createElement:tag=>new Element(tag)}});vm.runInContext(fs.readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/traceability-matrix.js'),'utf8'),context);const matrix=context.window.TraceabilityMatrix;
test('symmetric metadata fills both slots while directed reverse stays independent',()=>{
    const symmetric={id:1,source_requirement_id:1,target_requirement_id:2,is_symmetric:true,link_type:'Совместимо'};
    const directed={id:2,source_requirement_id:2,target_requirement_id:3,is_symmetric:false,link_type:'Уточняет'};
    const cells=matrix.cellLinks({links:[symmetric,directed]});assert.equal(cells.get('2:1').id,1);assert.equal(cells.has('3:2'),false);
    assert.equal(matrix.tooltip(symmetric,2,1),'Совместимо · #2 ↔ #1 · Симметричная связь');
    assert.equal(matrix.tooltip(directed,2,3),'Уточняет · #2 → #3');
});
test('export ignores view filters, blocks duplicate preparation and restores the button',async()=>{
    const button=new Element('button'),parent=new Element('div');parent.append(button);let fetches=0,downloads=0,release;
    const exportContext=vm.createContext({window:{CURRENT_PROJECT_ID:9,CURRENT_PROJECT_PERMISSIONS:['export_matrix']},document:{getElementById:id=>id==='exportMatrixBtn'?button:null,createElement:tag=>{const el=new Element(tag);el.click=()=>downloads++;return el;}},URL:{createObjectURL:()=> 'blob:test',revokeObjectURL:()=>{}},setTimeout:fn=>fn(),TraceReqAuth:{fetch:url=>{fetches++;assert.equal(url,'/api/projects/9/export/matrix');return new Promise(resolve=>{release=resolve;});}}});
    vm.runInContext(fs.readFileSync(path.join(__dirname,'../../src/tracereq/web/static/js/traceability-matrix.js'),'utf8'),exportContext);
    const api=exportContext.window.TraceabilityMatrix,first=api.exportXlsx();await api.exportXlsx();assert.equal(fetches,1);assert.equal(button.disabled,true);assert.equal(button.textContent,'Подготовка…');
    release({ok:true,blob:async()=>({})});await first;assert.equal(downloads,1);assert.equal(button.disabled,false);assert.equal(button.textContent,'Экспорт XLSX');
});

test('matrix only shows paging for axes spanning multiple pages', async () => {
    const root = new Element('div');
    const axis = {id: 1, title: 'Поставка', short_label: 'БТ', requirement_type_id: 1};
    const data = {rows: [axis], columns: [axis], links: [], row_total: 50, column_total: 51};
    const view = vm.createContext({
        window: {CURRENT_PROJECT_ID: 9},
        document: {
            getElementById: () => root,
            createElement: tag => Object.assign(new Element(tag), {classList: {add() {}}}),
        },
        Option: require('./dom.cjs').Option,
        URLSearchParams,
        TraceReqAuth: {
            fetch: async url => ({ok: true, json: async () => url.includes('/matrix/area') ? data : []}),
        },
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname,
        '../../src/tracereq/web/static/js/traceability-matrix.js'), 'utf8'), view);
    const controls = () => root.querySelectorAll('.trq-trace-controls')[1];
    await view.window.TraceabilityMatrix.show();
    assert.ok(root.querySelector('.trq-matrix'));
    assert.deepEqual(controls().children.map(button => button.hidden), [true, true, false, false]);
    data.column_total = 50;
    await view.window.TraceabilityMatrix.show();
    assert.equal(controls().hidden, true);
    data.row_total = 51;
    await view.window.TraceabilityMatrix.show();
    assert.deepEqual(controls().children.map(button => button.hidden), [false, false, true, true]);
});
