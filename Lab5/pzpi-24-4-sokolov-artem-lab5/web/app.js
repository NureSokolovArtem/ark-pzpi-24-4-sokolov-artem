import {api, byId as el, labels} from './request.js';

const prefix = '/demo/api/';
const reason = {criteria_met: 'Завершено за критерієм', timeout: 'Завершено за таймаутом'};
const nodes = {};
let snapshot = null;
let busy = false;

function tell(message, error = false) {
  el('notice').textContent = message;
  el('notice').classList.toggle('error', error);
}

function statusText(element, ok) {
  element.textContent = ok ? 'Готовий' : 'Недоступний';
  element.classList.toggle('error', !ok);
}

function reportRow(table, items) {
  const row = table.insertRow();
  for (const value of items) {
    const cell = row.insertCell();
    if (value instanceof HTMLElement) cell.append(value);
    else cell.textContent = value;
  }
}

function localTime(iso) {
  return new Date(iso).toLocaleString('uk-UA');
}

async function change(perform, message) {
  if (busy) return;
  busy = true;
  if (snapshot) render(snapshot);
  try {
    const resultMessage = await perform();
    tell(resultMessage || message);
  } catch (error) {
    tell((error.status ? 'HTTP ' + error.status + '. ' : '') + error.message, true);
  } finally {
    busy = false;
    await refresh();
  }
}

for (const label of ['A', 'B']) {
  const card = el('node-template').content.firstElementChild.cloneNode(true);
  const view = {};
  for (const element of card.querySelectorAll('[data-node]')) view[element.dataset.node] = element;
  const buttons = {};
  for (const button of card.querySelectorAll('[data-action]')) {
    buttons[button.dataset.action] = button;
    button.onclick = () => handleNode(label, button.dataset.action);
  }
  const form = card.querySelector('form');
  const input = form.querySelector('input');
  input.oninput = () => { input.dataset.editing = 'yes'; };
  form.onsubmit = event => {
    event.preventDefault();
    handleNode(label, 'interval', {seconds: Number(input.value)});
  };
  nodes[label] = {view, buttons, form, input};
  el('nodes').append(card);
}

function render(data) {
  const run = data.run;
  const live = Boolean(run && !run.finished_at);
  el('launch').disabled = live || busy || !el('version').value;
  el('run-status').textContent = run
    ? '№ ' + run.id + ' · ' + (reason[run.finish_reason] || 'Триває')
    : 'Очікується запуск';
  el('received').textContent = run ? run.received_count + '/' + run.target_count : '-';
  el('confirmed').textContent = run ? run.confirmed_count + '/' + run.target_count : '-';
  el('late').textContent = run ? run.late_event_count : '-';
  el('countdown').textContent = run
    ? (live ? Math.max(0, Math.ceil((new Date(run.deadline_at) - Date.now()) / 1000)) : 0) + ' с'
    : '-';
  for (const [label, dataNode] of Object.entries(data.nodes)) {
    const {view, buttons, form, input} = nodes[label];
    const local = dataNode.runs?.[run?.id];
    view.title.textContent = 'Вузол ' + labels[label];
    view.online.textContent = dataNode.reachable ? 'На зв’язку' : 'Без зв’язку';
    view.online.classList.toggle('error', !dataNode.reachable);
    view.delivery.textContent = local?.confirmed_locally ? 'Підтверджено на вузлі'
      : local ? 'Отримано повідомлення' : 'Очікує повідомлення';
    view.message.textContent = local?.message || '';
    view.queue.textContent = 'Черга ' + dataNode.queue.length + '/' + dataNode.queue_limit;
    view.uuid.textContent = dataNode.queue.map(item => item.payload.kind + ' · ' + item.payload.event_id).join(', ');
    const ack = dataNode.last_ack;
    view.ack.textContent = ack?.server_id ? 'Приймання: HTTP ' + ack.http + ' · ID ' + ack.server_id
      + (ack.late ? ' · запізніла' : '') : 'Сервер ще не підтвердив подій.';
    view.interval.textContent = 'Збережено: ' + dataNode.interval_seconds + ' с';
    if (!input.value || document.activeElement !== input && !input.dataset.editing) input.value = dataNode.interval_seconds;
    form.querySelector('[type="submit"]').disabled = busy;
    for (const button of Object.values(buttons)) button.disabled = busy;
    buttons.confirm.disabled ||= !local || local.confirmed_locally;
    buttons.link.textContent = dataNode.link_enabled ? 'Вимкнути зв’язок' : 'Відновити зв’язок';
    buttons.replay.disabled ||= !ack?.server_id || !dataNode.reachable;
    buttons.pair.disabled ||= !live;
  }
}

async function refresh() {
  try {
    snapshot = await api('/stand/api/state');
    render(snapshot);
  } catch (error) {
    tell('Стенд тимчасово недоступний. ' + error.message, true);
  }
}

async function health() {
  try {
    const data = await api(prefix + 'status');
    statusText(el('database'), data.database);
    statusText(el('backend'), data.api);
    for (const [label, value] of Object.entries(data.nodes)) statusText(el('health-' + label), value.online);
  } catch {
    for (const id of ['database', 'backend', 'health-A', 'health-B']) statusText(el(id), false);
  }
}

async function scenarios(preferred) {
  const select = el('version');
  const keep = preferred || select.value;
  const catalog = await api(prefix + 'scenarios');
  select.replaceChildren();
  for (const scenario of catalog) {
    for (const version of scenario.versions) {
      const option = new Option(scenario.title + ' · версія ' + version.version, version.id);
      option.dataset.timeout = String(version.timeout_seconds);
      select.append(option);
    }
  }
  if (keep) select.value = String(keep);
}

el('version').onchange = () => {
  const timeout = el('version').selectedOptions[0]?.dataset.timeout;
  const durations = el('timeout');
  if (timeout && !Array.from(durations.options).some(option => option.value === timeout)) {
    durations.add(new Option(timeout + ' с', timeout));
  }
  if (timeout) durations.value = timeout;
};

el('run-form').onsubmit = event => {
  event.preventDefault();
  change(async () => {
    await api(prefix + 'runs', {scenario_version_id: Number(el('version').value),
      timeout_seconds: Number(el('timeout').value)});
    el('pair-card').hidden = true;
    for (const node of Object.values(nodes)) node.view.replayed.textContent = '';
  }, 'Прогін запущено.');
};

function handleNode(label, action, fields = {}) {
  const messages = {confirm: 'Локальне підтвердження зареєстровано.', link: 'Стан зв’язку змінено.',
    pair: 'Створено одноразовий код.', interval: 'Інтервал збережено.', reset_interval: 'Відновлено типовий інтервал.',
    restart: 'Вузол перезапущено.', replay: 'Повтор перевірено.'};
  change(async () => {
    if (action === 'pair') {
      const pair = await api(prefix + 'pairing', {label});
      el('qr').src = pair.qr;
      el('mobile-url').href = pair.url;
      el('pair-detail').textContent = 'Вузол ' + labels[label] + ' · код чинний ' + pair.expires_in + ' с.';
      el('pair-card').hidden = false;
      el('pair-card').scrollIntoView({block: 'nearest'});
      return;
    }
    const payload = {op: action, ...fields};
    if (action === 'confirm') payload.run_id = snapshot.run.id;
    if (action === 'link') payload.enabled = !snapshot.nodes[label].link_enabled;
    const result = await api('/stand/api/nodes/' + label, payload);
    if (action === 'replay') nodes[label].view.replayed.textContent = 'Повтор: HTTP ' + result.status +
      ' · ID ' + result.server_id + (result.same_server_id ? ' · той самий запис' : '');
    if (action === 'restart' || action === 'reset_interval' || action === 'interval') {
      delete nodes[label].input.dataset.editing;
      if (action === 'restart') return messages.restart + ' Інтервал ' + result.interval_seconds +
        ' с, подій у черзі: ' + result.queued + '.';
    }
  }, messages[action]);
}

async function loadArchive() {
  const selected = el('reason').value;
  const data = await api(prefix + 'runs' + (selected ? '?reason=' + selected : ''));
  const table = el('runs-list');
  table.replaceChildren();
  for (const item of data) {
    const button = document.createElement('button');
    button.textContent = '№ ' + item.id;
    button.onclick = () => change(() => loadDetails(item.id), 'Відкрито прогін № ' + item.id + '.');
    reportRow(table, [button, localTime(item.started_at), reason[item.finish_reason] || 'Триває']);
  }
  if (!data.length) reportRow(table, ['Записів немає', '', '']);
}

async function loadDetails(id) {
  const {run, summary} = await api(prefix + 'runs/' + id);
  el('archive-run').textContent = 'Прогін № ' + id;
  el('archive-metrics').textContent = 'Отримали ' + run.received_count + '/' + run.target_count +
    ' · Підтвердили ' + run.confirmed_count + '/' + run.target_count + ' · Запізнілі події: ' + run.late_event_count;
  el('csv').href = prefix + 'runs/' + id + '/csv';
  const findings = el('findings');
  findings.replaceChildren();
  for (const result of summary.findings) {
    const li = document.createElement('li');
    li.textContent = result;
    findings.append(li);
  }
  const events = el('events');
  events.replaceChildren();
  const timeline = run.deliveries.flatMap(delivery =>
    delivery.events.map(event => ({code: delivery.node_code, ...event})));
  timeline.sort((a, b) => a.ingested_at.localeCompare(b.ingested_at));
  for (const event of timeline) {
    reportRow(events, [event.code, event.kind === 'received' ? 'Отримання' : 'Підтвердження',
      localTime(event.occurred_at), localTime(event.ingested_at), event.late ? 'Запізніла' : 'Вчасна']);
  }
  el('archive-detail').hidden = false;
}

async function loadAudit() {
  const records = await api(prefix + 'admin/audit');
  const table = el('audit-list');
  table.replaceChildren();
  for (const item of records) reportRow(table, [localTime(item.created_at), item.actor_role,
    item.action, item.target_type + ' #' + item.target_id]);
}

el('archive-form').onsubmit = event => {
  event.preventDefault();
  el('archive-detail').hidden = true;
  change(loadArchive, 'Архів оновлено.');
};
el('audit-refresh').onclick = () => change(loadAudit, 'Журнал оновлено.');
el('role-form').onsubmit = event => {
  event.preventDefault();
  change(async () => {
    const result = el('role-result');
    const label = el('admin-node').value;
    try {
      const data = await api(prefix + 'admin/check', {role: el('role').value, label,
        seconds: Number(el('admin-seconds').value)});
      delete nodes[label].input.dataset.editing;
      result.textContent = 'HTTP 200 · збережено ' + data.heartbeat_interval_seconds + ' с.';
      result.classList.remove('error');
      await loadAudit();
    } catch (error) {
      result.textContent = 'HTTP ' + error.status + ' · ' + error.message;
      result.classList.add('error');
    }
  }, 'Перевірку доступу завершено.');
};

el('scenario-form').onsubmit = event => {
  event.preventDefault();
  change(async () => {
    const version = await api(prefix + 'scenarios', {title: el('scenario-title').value,
      message: el('scenario-message').value, timeout_seconds: Number(el('scenario-duration').value)});
    await scenarios(version.id);
    el('version').onchange();
    await loadAudit();
  }, 'Версію сценарію збережено й обрано для запуску.');
};

for (const button of document.querySelectorAll('[data-section]')) {
  button.onclick = () => {
    tell('');
    for (const option of document.querySelectorAll('[data-section]')) {
      const current = option === button;
      option.setAttribute('aria-pressed', String(current));
      el(option.dataset.section).hidden = !current;
    }
    const reload = {archive: loadArchive, admin: loadAudit}[button.dataset.section];
    if (reload) reload().catch(error => tell(error.message, true));
  };
}

await scenarios().catch(error => tell(error.message, true));
await Promise.all([refresh(), health()]);
async function poll() {
  if (!busy) await Promise.all([refresh(), health()]);
  setTimeout(poll, 1600);
}
setTimeout(poll, 1600);
