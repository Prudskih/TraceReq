const {test} = require('node:test');
const assert = require('node:assert/strict');
const {stats, summarize} = require('../../tools/profile_graph.cjs');

test('profile reports nearest-rank percentiles and distinguishes absent samples', () => {
    assert.deepEqual(stats([]), {count: 0});
    assert.deepEqual(stats(Array.from({length: 20}, (_, i) => 20 - i)), {
        count: 20, total: 210, p50: 10, p95: 19, max: 20,
    });
});

test('profile attributes only overlapping layout and draw time to a stalled input', () => {
    const phase = {
        start: 100, end: 350,
        spans: [
            {name: 'step', start: 105, end: 120},
            {name: 'draw', start: 125, end: 200},
            {name: 'step', start: 201, end: 210},
            {name: 'draw', start: 218, end: 275},
        ],
        inputs: [{start: 115, handler: 215, draw: 275, next: 293}],
    };
    const result = summarize(phase, [
        {start: 20, end: 100}, {start: 110, end: 195}, {start: 350, end: 430},
    ]);
    assert.equal(result.elapsed, 250);
    assert.equal(result.step.total, 24);
    assert.equal(result.draw.total, 132);
    assert.deepEqual(result.longTasks, [{ms: 85, step: 10, draw: 70}]);
    assert.equal(result.inputDelay.p50, 100);
    assert.equal(result.stepDuringDelay.p50, 14);
    assert.equal(result.drawDuringDelay.p50, 75);
    assert.equal(result.inputToDraw.p50, 160);
    assert.equal(result.inputToNextFrame.p50, 178);
});
