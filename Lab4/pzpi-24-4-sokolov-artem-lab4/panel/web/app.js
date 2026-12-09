const root = document.getElementById('nodes');
const template = document.getElementById('node-template');
const notice = document.getElementById('message');
const start = document.getElementById('start');
const format = new Intl.NumberFormat('uk-UA', { maximumFractionDigits: 2 });
const views = {};
let snapshot = null;
let busy = 0;
let stateRequest = null;

const labels = {
    criteria_met: 'Завершено за критерієм',
    timeout: 'Завершено за таймаутом',
    queued: 'Подію додано до черги',
    acknowledged: 'Сервер підтвердив приймання',
    overflow: 'Чергу переповнено',
    configuration: 'Збережено інтервал',
    link: 'Змінено стан зв’язку',
    retry: 'Заплановано повтор',
    rejected: 'Сервер відхилив подію'
};

async function api(path, body) {
    const options = body === undefined ? {} : {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    };
    const response = await fetch('/stand/api' + path, options);
    const data = await response.json();
    if (!response.ok) {
        throw new Error(typeof data.detail === 'string' ? data.detail : 'Перевір заповнені поля.');
    }
    return data;
}

function show(message, isError = false) {
    notice.textContent = message;
    notice.classList.toggle('error', isError);
}

function write(node, selector, value) {
    node.querySelector('[data-view="' + selector + '"]').textContent = value;
}

function updateRun(run) {
    document.getElementById('run-description').textContent = run ?
        '№ ' + run.id + ' · ' + (labels[run.finish_reason] || 'Триває') : 'Очікується запуск';
    document.getElementById('received').textContent = run ? run.received_count + '/' + run.target_count : '–';
    document.getElementById('confirmed').textContent = run ? run.confirmed_count + '/' + run.target_count : '–';
    document.getElementById('late').textContent = run ? run.late_event_count : '–';
    let remaining = run ? '0 с' : '–';
    if (run && !run.finished_at) {
        remaining = Math.max(0, Math.ceil((Date.parse(run.deadline_at) - Date.now()) / 1000)) + ' с';
    }
    document.getElementById('remaining').textContent = remaining;
    start.disabled = busy > 0 || (run && !run.finished_at);
}

function updateNode(label, data, run) {
    const card = views[label];
    const active = run ? data.runs?.[String(run.id)] : null;
    const connection = card.querySelector('[data-view="network"]');
    connection.textContent = data.reachable ? 'На зв’язку' : data.link_enabled ? 'Підключення' : 'Без зв’язку';
    connection.className = 'badge ' + (data.reachable ? 'online' : data.link_enabled ? '' : 'offline');
    write(card, 'identity', 'ID ' + data.node_id + ' · LAB4-' + label);
    const lamp = card.querySelector('[data-view="led"]');
    lamp.className = 'led ' + (active ? active.confirmed_locally ? 'confirmed' : 'received' : '');
    const state = active ? active.confirmed_locally ? 'Підтверджено на вузлі' : 'Отримано повідомлення' :
        'Очікує повідомлення';
    write(card, 'signal-title', state);
    write(card, 'signal-text', data.error || (active ? active.message : ''));
    card.querySelector('[data-cmd="confirm"]').disabled = !active || active.confirmed_locally || busy > 0;
    const link = card.querySelector('[data-cmd="link"]');
    link.textContent = data.link_enabled ? 'Вимкнути зв’язок' : 'Відновити зв’язок';
    link.disabled = busy > 0;
    card.querySelector('[data-cmd="restart"]').disabled = busy > 0;
    card.querySelector('[data-cmd="replay"]').disabled = !data.link_enabled || !data.last_ack || busy > 0;
    for (const button of card.querySelectorAll('form button')) button.disabled = busy > 0;
    write(card, 'samples', data.samples.length ? data.samples.map(n => format.format(n)).join(' / ') + ' °C' : 'Показань: 0');
    write(card, 'average', data.average === null ? 'Середнє: –' : 'Середнє: ' + format.format(data.average) + ' °C');
    write(card, 'interval', 'Збережено: ' + data.interval_seconds + ' с');
    write(card, 'queue', data.queue.length + '/' + data.queue_limit);
    const first = data.queue[0];
    write(card, 'queue-details', first ? first.payload.kind + ' · UUID ' + first.payload.event_id : 'Черга порожня');
    write(card, 'loss', data.loss_count ? 'Втрачено через переповнення: ' + data.loss_count : '');
    const ack = data.last_ack;
    write(card, 'ack', ack ?
        'Остання подія: HTTP ' + ack.http + ' · ID ' + ack.server_id + (ack.late ? ' · запізніла' : '') :
        'Сервер ще не підтвердив подій.');
    const log = card.querySelector('[data-view="log"]');
    log.replaceChildren(...data.log.slice().reverse().map(entry => {
        const item = document.createElement('li');
        const detail = entry.data.http ? ' · HTTP ' + entry.data.http : '';
        item.textContent = entry.time.slice(11, 19) + ' · ' + labels[entry.type] + detail;
        return item;
    }));
}

function render() {
    if (!snapshot) return;
    updateRun(snapshot.run);
    for (const [label, data] of Object.entries(snapshot.nodes)) updateNode(label, data, snapshot.run);
}

function refresh() {
    if (!stateRequest) {
        stateRequest = api('/state').then(data => {
            snapshot = data;
            render();
        }).catch(error => show(error.message, true))
            .finally(() => { stateRequest = null; });
    }
    return stateRequest;
}

async function change(action) {
    if (busy || !snapshot) return;
    ++busy;
    render();
    try {
        await action();
    } catch (error) {
        show(error.message, true);
    } finally {
        if (stateRequest) await stateRequest;
        await refresh();
        --busy;
        render();
    }
}

async function send(label, payload, message) {
    const result = await api('/nodes/' + label, payload);
    if (payload.op === 'replay') {
        write(views[label], 'replay', 'Повтор: HTTP ' + result.status + ' · ID ' +
            (result.server_id ?? '–') + (result.same_server_id ? ' · той самий запис' : ''));
    }
    if (payload.op === 'restart') {
        message = 'Вузол ' + label + ': відновлено інтервал ' +
            result.interval_seconds + ' с і чергу (' + result.queued + ').';
    }
    show(message);
}

for (const label of ['A', 'B']) {
    const card = template.content.firstElementChild.cloneNode(true);
    views[label] = card;
    card.id = 'node-' + label;
    card.querySelector('.node-mark').textContent = label;
    write(card, 'title', 'Вузол ' + label);
    for (const id of ['temp', 'interval']) {
        card.querySelector('[data-input="' + id + '"]').id = label + '-' + id;
        card.querySelector('[data-label="' + id + '"]').htmlFor = label + '-' + id;
    }
    card.querySelector('[data-form="sample"]').addEventListener('submit', event => {
        event.preventDefault();
        change(() => send(label, {op: 'sample', temperature: Number(event.target.querySelector('input').value)}, 'Додано показання.'));
    });
    card.querySelector('[data-form="interval"]').addEventListener('submit', event => {
        event.preventDefault();
        change(() => send(label, {op: 'interval', seconds: Number(event.target.querySelector('input').value)}, 'Інтервал збережено.'));
    });

    const messages = {
        confirm: 'Локальне підтвердження зареєстровано.',
        link: 'Стан зв’язку змінено.',
        replay: 'Повтор перевірено.',
        reset_interval: 'Відновлено типовий інтервал.'
    };
    for (const button of card.querySelectorAll('[data-cmd]')) {
        button.addEventListener('click', () => change(() => {
            const op = button.dataset.cmd;
            const payload = {op};
            if (op === 'confirm') payload.run_id = snapshot.run.id;
            if (op === 'link') payload.enabled = !snapshot.nodes[label].link_enabled;
            return send(label, payload, messages[op]);
        }));
    }
    root.appendChild(card);
}

document.getElementById('start-form').addEventListener('submit', event => {
    event.preventDefault();
    change(async () => {
        const run = await api('/runs', {timeout_seconds: Number(document.getElementById('timeout').value)});
        snapshot = {...snapshot, run};
        render();
        for (const card of Object.values(views)) write(card, 'replay', '');
        show('Розпочато прогін № ' + run.id + '.');
    });
});

refresh();
setInterval(refresh, 850);
