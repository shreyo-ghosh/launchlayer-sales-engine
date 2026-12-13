const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const dashboard = fs.readFileSync('docs/friday-next/index.html', 'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
new vm.Script(dashboard);
const initialization = dashboard.slice(0, dashboard.indexOf('function clock()'));

function harness(fetch) {
    const elements = new Map();
    const getElementById = id => {
        if (!elements.has(id)) elements.set(id, {
            children: [], disabled: false,
            replaceChildren(...children) { this.children = children; },
            append(...children) { this.children.push(...children); },
            querySelectorAll() { return []; },
        });
        return elements.get(id);
    };
    let now = 10000;
    const context = vm.createContext({
        fetch, AbortSignal, TypeError,
        window: {addEventListener() {}},
        document: {getElementById, querySelectorAll: () => [], createElement: () => getElementById(Symbol())},
        Date: class extends Date { static now() { return now; } },
        setTimeout(resolve, ms) { now += ms; queueMicrotask(resolve); },
    });
    const run = source => vm.runInContext(source, context);
    run(initialization.replace(/^draw\(0\);\r?$/m, ''));
    run("access='test-session';ssoExpiry=Infinity;ssoConfig={endpoint:'https://example.test/chat'}");
    return {run, getElementById, now: () => now};
}

test('dashboard requests are serialized and paced across endpoints', async () => {
    let active = 0;
    const calls = [];
    const {run, now} = harness(async (url, options) => {
        assert.equal(++active, 1);
        calls.push([JSON.parse(options.body).action, now()]);
        await Promise.resolve();
        active--;
        return new Response('{}');
    });
    await run("Promise.all([request('executive_status'),refreshNickFury(),request('spiderman_status'),request('sales_read')])");
    assert.deepEqual(calls.map(([action]) => action), [
        'executive_status', 'nick_fury_status', 'spiderman_status', 'sales_read',
    ]);
    assert.ok(calls.slice(1).every(([, start], i) => start - calls[i][1] >= 1000));
});

test('a read recovers from browser and HTTP failures within three attempts', async () => {
    const starts = [];
    const {run, now} = harness(async () => {
        starts.push(now());
        if (starts.length === 1) throw new TypeError('failed');
        if (starts.length === 2) return new Response(null, {status: 429, headers: {'Retry-After': '3'}});
        return new Response('{"ok":true}');
    });
    assert.equal((await run("request('r5_analytics_view')")).ok, true);
    assert.deepEqual(starts, [10000, 11000, 14000]);
});

test('retry budget, authorization failures, long server backoff and write-like actions', async () => {
    for (const [action, status, attempts, headers] of [
        ['executive_status', 503, 3],
        ['executive_status', 403, 1],
        ['executive_status', 429, 1, {'Retry-After': '60'}],
        ['sales_read', 503, 1],
        ['sales_authorize_send', 503, 1],
        ['r5_analytics_refresh', 503, 1],
    ]) {
        let count = 0;
        const {run} = harness(async () => {
            count++;
            return new Response(null, {status, headers});
        });
        await assert.rejects(run("request('" + action + "')"), {status});
        assert.equal(count, attempts, action);
    }
});

test('queued work drops stale credentials before making a request', async () => {
    let calls = 0;
    const {run} = harness(async () => { calls++; return new Response('{}'); });
    const read = run("request('executive_status')");
    run("access='new-session'");
    await assert.rejects(read, {status: 401});
    assert.equal(calls, 0);
});

test('a failing panel preserves the last report and clears the stale label on recovery', async () => {
    let failing = false;
    const {run, getElementById} = harness(async () => failing
        ? new Response(null, {status: 503})
        : Response.json({status: 'READY', day: 'today', drafts: [{channel: 'Test', title: 'Draft', copy: 'Copy'}]}));
    await run('refreshSpiderMan()');
    const [draft] = getElementById('spidermanDrafts').children;
    assert.ok(draft);
    failing = true;
    await run('refreshSpiderMan()');
    assert.equal(getElementById('spidermanDrafts').children[0], draft);
    assert.match(getElementById('spidermanState').textContent, /HTTP 503.*last successful data/);
    failing = false;
    await run('refreshSpiderMan()');
    assert.match(getElementById('spidermanState').textContent, /^READY/);
});

test('FRIDAY collector trust uses the exact immutable main-branch OIDC subject', () => {
    const terraform = fs.readFileSync('friday-next/main.tf', 'utf8');
    const subjects = [...terraform.matchAll(/"token\.actions\.githubusercontent\.com:sub"\s*=\s*"([^"]+)"/g)];
    assert.deepEqual(subjects.map(match => match[1]), [
        'repo:shreyo-ghosh@90380532/launchlayer-sales-engine@1486013292:ref:refs/heads/main',
    ]);
});
