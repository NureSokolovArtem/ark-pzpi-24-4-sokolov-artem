import {api, byId as el, labels} from './request.js';

const root = '/demo/api/mobile/';
let ticket = location.hash.slice(1);
let bound = false;
let confirming = false;
if (ticket) history.replaceState(null, '', '/mobile/');
el('claim').disabled = !ticket;

function message(text) {
  el('mobile-status').textContent = text;
}

async function refresh() {
  const data = await api(root + 'state');
  bound = true;
  el('mobile-node').textContent = 'Вузол ' + labels[data.label] + ' · прогін № ' + data.run_id;
  const descriptions = {received: 'Повідомлення отримано.', confirmed: 'Сервер зарахував підтвердження.',
    expired: 'Дедлайн минув.', unconfirmed: 'Підтвердження не зараховано.'};
  message(descriptions[data.status] || 'Очікується повідомлення.');
  el('confirm').disabled = confirming || !data.can_confirm;
}

el('claim').onclick = async () => {
  el('claim').disabled = true;
  try {
    await api(root + 'claim', {ticket});
    ticket = '';
    el('claim').hidden = true;
    await refresh();
  } catch (error) {
    message(error.message);
  }
};

el('confirm').onclick = async () => {
  confirming = true;
  el('confirm').disabled = true;
  try {
    await api(root + 'confirm', {});
    confirming = false;
    await refresh();
  } catch (error) {
    confirming = false;
    message(error.message);
  }
};

if (!ticket) refresh().catch(error => message(error.message));
setInterval(() => {
  if (bound) refresh().catch(error => {
    bound = false;
    el('confirm').disabled = true;
    message(error.message);
  });
}, 1400);
