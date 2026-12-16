import assert from 'node:assert/strict';

async function sendBefore(label, payload, message, io) {
    const result = await io.api('/nodes/' + label, payload);
    if (payload.op === 'replay') {
        io.writeReplay(label, result);
    }
    if (payload.op === 'restart') {
        message = 'Вузол ' + label + ': відновлено інтервал ' +
            result.interval_seconds + ' с і чергу (' + result.queued + ').';
    }
    io.show(message);
}

async function sendAfter(label, payload, message, io) {
    const result = await io.api('/nodes/' + label, payload);
    if (payload.op === 'replay') {
        io.writeReplay(label, result);
    }
    const displayMessage = payload.op === 'restart'
        ? 'Вузол ' + label + ': відновлено інтервал ' +
            result.interval_seconds + ' с і чергу (' + result.queued + ').'
        : message;
    io.show(displayMessage);
}

async function trace(send, op) {
    const calls = [];
    const io = {
        async api(path, payload) {
            calls.push(['api', path, payload.op]);
            if (op === 'failure') {
                throw new Error('API unavailable');
            }
            return {interval_seconds: 4, queued: 1, status: 200, server_id: 8};
        },
        writeReplay(label, result) {
            calls.push(['replay', label, result.status, result.server_id]);
        },
        show(value) {
            calls.push(['show', value]);
        },
    };
    try {
        await send('B', {op}, 'Операцію виконано.', io);
    } catch (error) {
        calls.push(['error', error.message]);
    }
    return calls;
}

const cases = [
    ['interval', [['show', 'Операцію виконано.']]],
    ['restart', [['show', 'Вузол B: відновлено інтервал 4 с і чергу (1).']]],
    ['replay', [['replay', 'B', 200, 8], ['show', 'Операцію виконано.']]],
    ['failure', [['error', 'API unavailable']]],
];

for (const [op, expected] of cases) {
    const before = await trace(sendBefore, op);
    const after = await trace(sendAfter, op);
    assert.deepEqual(after, before);
    assert.deepEqual(after, [['api', '/nodes/B', op], ...expected]);
    console.log(op + ': ' + JSON.stringify(after));
}
console.log('OK: ' + cases.length + ' cases');
