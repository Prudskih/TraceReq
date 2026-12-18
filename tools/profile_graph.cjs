// Run with Node and playwright-core. GRAPH_BROWSER selects an installed Chromium channel.
// Example: GRAPH_BROWSER=msedge node tools/profile_graph.cjs 10000 3
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const assets = path.join(__dirname, '../src/tracereq/web/static');
const round = value => Math.round(value * 10) / 10;

function stats(samples) {
    if (!samples.length) return {count: 0};
    const sorted = [...samples].sort((a, b) => a - b);
    const percentile = p => round(sorted[Math.ceil(p * sorted.length) - 1]);
    return {
        count: samples.length, total: round(samples.reduce((a, b) => a + b, 0)),
        p50: percentile(.5), p95: percentile(.95), max: percentile(1),
    };
}

function summarize({start, end, spans, inputs, iterations}, tasks) {
    const duration = name => stats(spans.filter(s => s.name === name).map(s => s.end - s.start));
    const overlap = (name, from, to) => spans.filter(s => s.name === name).reduce((total, s) =>
        total + Math.max(0, Math.min(to, s.end) - Math.max(from, s.start)), 0);
    const longTasks = tasks.filter(t => t.start < end && t.end > start).map(t => {
        return {
            ms: round(t.end - t.start),
            step: round(overlap('step', t.start, t.end)),
            draw: round(overlap('draw', t.start, t.end)),
        };
    });
    return {
        elapsed: round(end - start), iterations, index: duration('index'), seed: duration('seed'),
        visible: duration('visible'), step: duration('step'), draw: duration('draw'),
        longTasks,
        inputDelay: stats(inputs.map(i => i.handler - i.start)),
        stepDuringDelay: stats(inputs.map(i => overlap('step', i.start, i.handler))),
        drawDuringDelay: stats(inputs.map(i => overlap('draw', i.start, i.handler))),
        inputToDraw: stats(inputs.map(i => i.draw - i.start)),
        inputToNextFrame: stats(inputs.map(i => i.next - i.start)),
    };
}

// This function runs in the test page. No clock synchronization with Node is needed.
function install(count) {
    const requirements = Array.from({length: count}, (_, i) => ({
        id: i + 1, title: 'Requirement ' + (i + 1), requirement_type_id: i % 5 + 1,
    }));
    const links = [];
    for (let id = 1; id < count; id++) {
        for (const offset of [1, 10]) {
            if (id + offset <= count) links.push({
                id: links.length + 1, source_requirement_id: id, target_requirement_id: id + offset,
                link_type_id: offset === 1 ? 1 : 2, link_type: 'Depends on',
            });
        }
    }
    const types = Array.from({length: 5}, (_, i) => ({id: i + 1, name: 'Type ' + i, is_active: true}));
    window.CURRENT_PROJECT_ID = 1;
    window.CURRENT_USER_ID = 1;
    window.TraceReqAuth = {fetch: async url => ({
        ok: true, json: async () => url.endsWith('/graph?full=true') ? {requirements, links} : types,
    })};
    const now = () => performance.now();
    const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
    const tasks = [], phases = {};
    const record = entries => tasks.push(...entries.map(e => ({
        start: e.startTime, end: e.startTime + e.duration,
    })));
    if (!PerformanceObserver.supportedEntryTypes.includes('longtask')) throw Error('No Long Tasks API');
    const observer = new PerformanceObserver(list => record(list.getEntries()));
    observer.observe({type: 'longtask'});
    let phase, positions, scratch, pending, down, signal;
    function measure(name, fn, args) {
        const start = now();
        const result = fn(...args);
        if (phase) phase.spans.push({name, start, end: now()});
        return result;
    }
    for (const name of ['index', 'seed', 'visible', 'step']) {
        const fn = TraceReqGraphModel[name];
        TraceReqGraphModel[name] = (...args) => {
            if (name === 'seed') {
                positions = args[1];
                const set = positions.set.bind(positions);
                positions.set = (id, position) => {
                    if (phase?.name.startsWith('drag')) phase.moved = true;
                    return set(id, position);
                };
            }
            if (name === 'step') {
                phase.iterations++;
                if (signal) {
                    signal = false;
                    window.stepStarted();
                }
                // Keep the same frame schedule but freeze coordinates for the draw control.
                if (phase.name === 'drawOnly' || phase.name.endsWith('DuringDraw')) return 1;
                if (phase.name === 'layoutOnly') args[1] = scratch;
            }
            return measure(name, fn, args);
        };
    }
    const canvas = () => document.querySelector('canvas');
    function input(event) {
        if (!phase || event.target !== canvas()) return;
        const sample = {start: event.timeStamp, handler: now()};
        if (event.type === 'pointerdown') down = sample;
        if (event.type === 'wheel' || (event.type === 'pointermove' && event.buttons === 1)) {
            pending = down || sample;
            down = null;
        }
    }
    for (const name of ['wheel', 'pointerdown', 'pointermove']) {
        document.addEventListener(name, input, {capture: true, passive: true});
    }
    window.probe = {
        async start(name, interrupt = false) {
            scratch = name === 'layoutOnly' ? new Map([...positions].map(([id, p]) => [id, {...p}])) : null;
            await frame();
            phase = phases[name] = {name, start: now(), spans: [], inputs: [], iterations: 0};
            signal = interrupt;
        },
        draw(fn) {
            if (phase?.name === 'layoutOnly') return;
            measure('draw', fn, []);
            if (pending) {
                const sample = pending;
                pending = null;
                sample.draw = now();
                phase.inputs.push(sample);
                // A frame boundary after Canvas commands, not physical display latency.
                requestAnimationFrame(() => { sample.next = now(); });
            }
        },
        ready(n) { return phase.inputs.length === n && phase.inputs[n - 1].next !== undefined; },
        async finish() {
            await frame();
            await frame();
            phase.end = now();
            if (phase.name.startsWith('drag') && !phase.moved) throw Error('Dragged background instead of node');
            phase = null;
        },
        rebuild() { return document.querySelector('.trq-graph-actions button:last-child').onclick(); },
        point() {
            const rect = canvas().getBoundingClientRect();
            const transform = canvas().getContext('2d').getTransform();
            let best;
            for (const [id, p] of positions) {
                const {x, y} = transform.transformPoint(p);
                const distance = Math.hypot(x - rect.width / 2, y - rect.height / 2);
                if (!best || distance < best.distance) best = {id, x, y, distance};
            }
            return {x: rect.left + best.x, y: rect.top + best.y, id: best.id, ...this.state(best.id)};
        },
        state(id) {
            return {scale: canvas().getContext('2d').getTransform().a, position: {...positions.get(id)}};
        },
        result() {
            record(observer.takeRecords());
            observer.disconnect();
            if (positions.size !== count || [...positions.values()].some(p =>
                !Number.isFinite(p.x) || !Number.isFinite(p.y))) throw Error('Invalid graph positions');
            return {phases, tasks, links: links.length, canvas: [canvas().width, canvas().height]};
        },
    };
}

async function profile(browser, count) {
    const page = await browser.newPage({viewport: {width: 1440, height: 960}, deviceScaleFactor: 1});
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    // A fresh test origin gives the graph real, isolated session and position storage.
    await page.route('**/*', route => route.fulfill({contentType: 'text/html', body:
        '<!doctype html><body class="trq-app"><div class="trq-topbar"></div>' +
        '<div class="trq-shell"><aside></aside><main class="trq-content">' +
        '<header class="trq-page-header"><h1>Полный граф связей</h1></header>' +
        '<section id="fullGraph" class="trq-graph-root"></section></main></div>'}));
    await page.goto('http://127.0.0.1/graph-profile');
    for (const css of ['style', 'workspace']) {
        await page.addStyleTag({path: path.join(assets, 'css', css + '.css')});
    }
    await page.addScriptTag({path: path.join(assets, 'js/graph-model.js')});
    await page.evaluate(install, count);
    // Time the private draw callback in the in-memory test copy only.
    const script = fs.readFileSync(path.join(assets, 'js/traceability-graph.js'), 'utf8');
    const hook = 'frame=false;draw();';
    assert.equal(script.split(hook).length, 2, 'Update the draw probe for the current renderer');
    await page.addScriptTag({content: script.replace(hook, 'frame=false;probe.draw(draw);')});
    let notify;
    await page.exposeFunction('stepStarted', () => notify());
    await page.evaluate(async () => {
        await probe.start('initial');
        await TraceabilityGraph.mount(document.getElementById('fullGraph'), {full: true});
        await probe.finish();
    });
    assert.equal(await page.locator('.error-text').textContent(), '');
    for (const name of ['layoutOnly', 'drawOnly', 'rebuild']) {
        await page.evaluate(async name => {
            await probe.start(name);
            await probe.rebuild();
            await probe.finish();
        }, name);
    }
    const interruptions = ['zoomDuringDraw', 'zoomDuringLayout', 'dragDuringDraw', 'dragDuringLayout'];
    for (const name of ['zoom', 'drag', ...interruptions]) {
        const zoom = name.startsWith('zoom'), interrupt = interruptions.includes(name);
        const point = await page.evaluate(() => probe.point());
        await page.mouse.move(point.x, point.y);
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
        const started = new Promise(resolve => { notify = resolve; });
        await page.evaluate(([name, interrupt]) => probe.start(name, interrupt), [name, interrupt]);
        const rebuilding = interrupt ? page.evaluate(() => probe.rebuild()) : null;
        if (interrupt) await Promise.race([started, rebuilding.then(() => {throw Error('No layout step');})]);
        if (!zoom) await page.mouse.down();
        for (let i = 1; i <= (interrupt ? 1 : 12); i++) {
            if (zoom) await page.mouse.wheel(0, i % 2 ? -100 : 100);
            else await page.mouse.move(point.x + i * 5, point.y + i * 2);
            await page.waitForFunction(n => probe.ready(n), i);
            if (i === 1) {
                const state = await page.evaluate(id => probe.state(id), point.id);
                if (zoom) assert.notEqual(state.scale, point.scale);
                else if (!interrupt) assert.notDeepEqual(state.position, point.position);
            }
        }
        if (!zoom) await page.mouse.up();
        await rebuilding;
        await page.evaluate(() => probe.finish());
        if (zoom && interrupt) {
            // Start each interrupted gesture at the fitted scale.
            await page.mouse.wheel(0, 100);
            await page.waitForFunction(p => Math.abs(probe.state(p.id).scale - p.scale) < 1e-8, point);
        }
    }
    const {phases, tasks, links, canvas} = await page.evaluate(() => probe.result());
    await page.close();
    assert.deepEqual(errors, []);
    const metrics = Object.fromEntries(Object.entries(phases).map(([k, v]) => [k, summarize(v, tasks)]));
    assert.ok(metrics.initial.step.count && metrics.initial.draw.count);
    assert.equal(metrics.layoutOnly.step.count, metrics.rebuild.step.count);
    assert.equal(metrics.drawOnly.draw.count, metrics.rebuild.draw.count);
    for (const key of interruptions) {
        assert.ok(metrics[key].iterations > 0 && metrics[key].iterations < metrics.rebuild.step.count,
            'Input did not interrupt layout');
    }
    return {links, canvas, metrics};
}

async function main() {
    const {chromium} = require('playwright-core');
    const nodes = Number(process.argv[2] || 10000), rounds = Number(process.argv[3] || 3);
    assert.ok(Number.isSafeInteger(nodes) && nodes >= 20 && Number.isSafeInteger(rounds) && rounds > 0);
    const channel = process.env.GRAPH_BROWSER || (process.platform === 'win32' ? 'msedge' : 'chromium');
    const browser = await chromium.launch({channel, headless: true});
    try {
        const runs = [];
        for (let i = 0; i < rounds; i++) runs.push(await profile(browser, nodes));
        console.log(JSON.stringify({
            channel, browser: browser.version(), platform: process.platform, node: process.version,
            playwright: require('playwright-core/package.json').version, nodes, unit: 'ms', runs,
        }, null, 2));
    } finally {
        await browser.close();
    }
}

if (require.main === module) main().catch(error => {console.error(error); process.exitCode = 1;});
module.exports = {stats, summarize};
