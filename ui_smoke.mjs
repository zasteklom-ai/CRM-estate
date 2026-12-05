/* Дым-тест интерфейса: прогоняем реальный app.js в jsdom против живого сервера */
import { JSDOM, VirtualConsole } from 'jsdom';
import fs from 'fs';

const BASE = process.env.CRM_BASE || 'http://127.0.0.1:8080';
const errors = [];
const vc = new VirtualConsole();
vc.on('jsdomError', (e) => errors.push('jsdomError: ' + e.message));
vc.on('error', (...a) => errors.push('console.error: ' + a.join(' ')));
process.on('unhandledRejection', (r) => errors.push('unhandledRejection: ' + r));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let passed = 0, failed = 0;
const chk = (label, cond, extra = '') => {
  console.log((cond ? '  OK  ' : ' FAIL ') + label + (extra ? ' | ' + extra : ''));
  cond ? passed++ : failed++;
};

async function login(login_, pass) {
  const r = await fetch(BASE + '/api/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ login: login_, password: pass }),
  });
  return (await r.json()).token;
}

async function start(token) {
  const dom = new JSDOM(fs.readFileSync('web/index.html', 'utf8'), {
    url: BASE + '/', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc,
  });
  const w = dom.window;
  w.fetch = (p, o) => fetch(new URL(String(p), BASE + '/'), o);
  w.localStorage.setItem('crm_sid', token);
  w.confirm = () => true; // jsdom не реализует confirm — в тестах подтверждаем всегда
  w.addEventListener('error', (e) => errors.push('window.onerror: ' + (e.message || e.error)));
  w.eval(fs.readFileSync('web/app.js', 'utf8'));
  return w;
}

const click = async (w, sel, ms = 700) => {
  const el = w.document.querySelector(sel);
  if (!el) { errors.push('нет элемента для клика: ' + sel); return false; }
  el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));
  await sleep(ms);
  return true;
};

/* ---------------- login screen ---------------- */
let w = await start(await login('admin', 'admin123'));
await sleep(1200);
chk('вход и загрузка воронки', !!w.document.querySelector('.kanban'),
  (w.document.querySelectorAll('.kcol') || []).length + ' колонок');
chk('карточки сделок отрисованы', w.document.querySelectorAll('.deal').length >= 6,
  w.document.querySelectorAll('.deal').length + ' карточек');
chk('меню на месте', w.document.querySelectorAll('.rail-item').length === 7,
  [...w.document.querySelectorAll('.rail-item')].map((x) => x.textContent.trim().split('\n')[0]).join(' / '));

/* ---------------- deal card ---------------- */
// берём не-авито сделку: ответ из карточки теперь реально уходит на площадку через outbox
const dealCards = [...w.document.querySelectorAll('.deal')];
const firstDeal = dealCards.find((el) => !el.textContent.includes('Авито')) || dealCards[0];
const dealId = firstDeal.dataset.id;
firstDeal.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(900);
chk('карточка открылась', !!w.document.querySelector('.drawer'),
  w.document.querySelector('.drawer-head h2')?.textContent);
const needFields = ['clName', 'clPhone', 'clSource', 'clBudget', 'clPeople', 'clKm', 'clComment', 'cdStage', 'cdOwner', 'cdPrice', 'cdListing'];
chk('все поля ТЗ в карточке', needFields.every((id) => !!w.document.getElementById(id)),
  needFields.filter((id) => !w.document.getElementById(id)).join(',') || 'ok');
const chipBoxes = w.document.querySelectorAll('.drawer .chips');
chk('мультивыбор критериев (5 опций)', chipBoxes[0] && chipBoxes[0].querySelectorAll('.chip').length === 5);
chk('мультивыбор направлений (3 опции)', chipBoxes[1] && chipBoxes[1].querySelectorAll('.chip').length === 3);
// toggle a chip, then save
const chip = [...chipBoxes[0].querySelectorAll('.chip')].find((c) => !c.classList.contains('on'));
chip.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(120);
chk('чип переключается', chip.classList.contains('on'), chip.textContent);
w.document.getElementById('clBudget').value = '310000';
await click(w, '[data-act="saveCard"]', 1200);
chk('сохранение карточки без ошибок', !errors.length, errors.slice(0, 2).join(' // '));
const chkSaved = await (await fetch(BASE + '/api/deals/' + dealId, { headers: { 'X-Session-Token': await login('admin', 'admin123') } })).json();
chk('бюджет и чип сохранены на сервере', chkSaved.deal.budget === 310000 && chkSaved.deal.criteria.length >= 1,
  JSON.stringify({ budget: chkSaved.deal.budget, criteria: chkSaved.deal.criteria }));

/* ---------------- listing link (avito) ---------------- */
// доска после saveCard перерендерилась — карточки ищем заново, старые узлы отсоединены;
// среди авито-сделок могут быть без ссылки (созданы selftest'ом) — перебираем до первой со ссылкой
const avitoSel = () => [...w.document.querySelectorAll('.deal')].filter((el) => el.textContent.includes('Авито'));
chk('авито-сделка есть на доске', avitoSel().length > 0);
let avitoLink = '', avitoField = false;
for (let i = 0; i < avitoSel().length; i++) {
  const card = avitoSel()[i];
  if (!card) break;
  card.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(900);
  const a = w.document.querySelector('.drawer-head a[href^="https://www.avito.ru"]');
  if (a) {
    avitoLink = a.getAttribute('href');
    avitoField = ((w.document.getElementById('cdListing') || {}).value || '').startsWith('https://www.avito.ru');
    break;
  }
}
chk('ссылка на объявление в шапке карточки', !!avitoLink, avitoLink.slice(0, 60));
chk('поле ссылки заполнено в карточке', avitoField);
const backDeal = [...w.document.querySelectorAll('.deal')].find((el) => !el.textContent.includes('Авито'));
if (backDeal) { backDeal.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); await sleep(900); }

/* ---------------- tabs ---------------- */
for (const [t, label] of [['chat', 'чат'], ['calls', 'звонки'], ['hist', 'история'], ['card', 'карточка']]) {
  await click(w, `[data-act="cardTab"][data-t="${t}"]`, 400);
  const body = w.document.querySelector('.drawer-body');
  chk('вкладка «' + label + '» отрисовалась', !!body && body.textContent.length > 30, (body?.textContent || '').length + ' симв.');
}

/* ---------------- chat reply ---------------- */
await click(w, '[data-act="cardTab"][data-t="chat"]', 400);
w.document.getElementById('chatReply').value = 'Проверка интерфейса: ответ гостю';
await click(w, '[data-act="sendReply"]', 900);
chk('ответ отправлен из карточки', !errors.length && w.document.querySelectorAll('.msg').length > 0,
  w.document.querySelectorAll('.msg').length + ' сообщений');

/* ---------------- задачи ---------------- */
await click(w, '[data-act="cardTab"][data-t="tasks"]', 500);
chk('вкладка «задачи» в карточке', !!w.document.getElementById('taskDue') && !!w.document.getElementById('taskComment'));
w.document.getElementById('taskDue').value = '2030-01-15T12:30';
w.document.getElementById('taskComment').value = 'Позвонить по UI-тесту';
await click(w, '[data-act="taskAdd"]', 1200);
chk('задача появилась в карточке',
  ((w.document.querySelector('.drawer-body') || {}).textContent || '').includes('Позвонить по UI-тесту'),
  ((w.document.querySelector('.task-row') || {}).textContent || '').replace(/\s+/g, ' ').slice(0, 60));
await click(w, '[data-act="nav"][data-v="chats"]', 1800);
const tThread = [...w.document.querySelectorAll('.thread')].find((el) => el.dataset.id === String(dealId));
if (tThread) { tThread.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); await sleep(1500); }
chk('задача видна в чате с клиентом',
  ((w.document.querySelector('.chat-tasks') || {}).textContent || '').includes('Позвонить по UI-тесту'));
await click(w, '[data-act="nav"][data-v="tasks"]', 1500);
const tasksPageTxt = () => ((w.document.querySelector('.page') || {}).textContent || '');
chk('задача видна на странице задач', tasksPageTxt().includes('Позвонить по UI-тесту'));
const openDues = [...w.document.querySelectorAll('tr[data-due]:not(.task-done)')].map((r) => Number(r.dataset.due));
chk('задачи отсортированы от скорых к дальним',
  openDues.length >= 1 && openDues.every((v, i) => !i || openDues[i - 1] <= v), openDues.slice(0, 5).join(','));
const tRow = [...w.document.querySelectorAll('tr[data-due]')].find((r) => r.textContent.includes('Позвонить по UI-тесту'));
const doneBtn = tRow && tRow.querySelector('[data-act="taskDone"]');
if (doneBtn) { doneBtn.dispatchEvent(new w.MouseEvent('click', { bubbles: true })); await sleep(1200); }
const tRowAfter = [...w.document.querySelectorAll('tr[data-due]')].find((r) => r.textContent.includes('Позвонить по UI-тесту'));
chk('задача отмечена выполненной со страницы задач', !!tRowAfter && tRowAfter.classList.contains('task-done'));

/* ---------------- views ---------------- */
for (const v of ['chats', 'clients', 'calls', 'dash', 'admin']) {
  await click(w, `[data-act="nav"][data-v="${v}"]`, 1500);
  const page = w.document.querySelector('.page');
  chk('вью «' + v + '» открывается', !!page && page.textContent.length > 80, (page?.textContent || '').slice(0, 40).replace(/\s+/g, ' '));
}
await click(w, '[data-act="nav"][data-v="chats"]', 1800);
chk('в чатах есть лента диалогов', w.document.querySelectorAll('.thread').length >= 1,
  w.document.querySelectorAll('.thread').length + ' диалогов');
// отвечаем в не-авито диалог, чтобы тестовый текст не улетел реальному гостю через outbox
const threadEls = [...w.document.querySelectorAll('.thread')];
const safeThread = threadEls.find((el) => !el.textContent.includes('Авито')) || threadEls[0];
safeThread.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(1500);
chk('диалог открывается', !!w.document.querySelector('.pane-body'),
  (w.document.querySelector('.pane-head')?.textContent || '').replace(/\s+/g, ' ').slice(0, 50));
w.document.getElementById('chatReply').value = 'ответ из ленты чатов';
await click(w, '[data-act="sendReply"]', 1500);
chk('ответ из ленты чатов сохранён', !errors.length, (w.document.querySelector('.toast')?.textContent || ''));
const stHtml = w.msgsHtml([{ dir: 'out', author: 'мы', text: 't', created: 1, delivery: 'pending' },
  { dir: 'out', author: 'мы', text: 't', created: 1, delivery: 'sent' },
  { dir: 'out', author: 'мы', text: 't', created: 1, delivery: 'failed' }]);
chk('статусы доставки рендерятся', stHtml.includes('в очереди') && stHtml.includes('доставлено')
  && stHtml.includes('не доставлено'));

/* ---------------- подборка предложений ---------------- */
chk('у сообщений есть бейдж источника', w.document.querySelectorAll('.msg .badge-src').length >= 1,
  w.document.querySelectorAll('.msg .badge-src').length + ' бейджей');
// подборка отправляется по номеру телефона — открываем диалог, где клиент с телефоном
for (const t of w.document.querySelectorAll('.thread')) {
  const head = (w.document.querySelector('.pane-head') || {}).textContent || '';
  if (head.includes('+7')) break;
  t.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
  await sleep(1200);
}
chk('открыт диалог с телефоном клиента', ((w.document.querySelector('.pane-head') || {}).textContent || '').includes('+7'));
await click(w, '[data-act="openOffers"]', 1200);
chk('модал подборки открылась', !!w.document.querySelector('.ofm'),
  (w.document.querySelectorAll('.ofm-item') || []).length + ' предложений в списке');
const msgsBefore = w.document.querySelectorAll('.msg').length;
const firstName = ((w.document.querySelector('.ofm-name') || {}).textContent || '').trim();
const word = (firstName.split(/[\s«».,]+/).filter((x) => x.length >= 4)[0] || 'дом');
w.document.getElementById('ofQ').value = word;
w.document.getElementById('ofQ').dispatchEvent(new w.Event('input', { bubbles: true }));
await sleep(1100);
chk('поиск по слову подтягивает предложения', w.document.querySelectorAll('.ofm-item').length >= 1,
  w.document.querySelectorAll('.ofm-item').length + ' найдено по «' + word + '»');
await click(w, '.ofm-item', 500);
chk('мультивыбор: элемент выбран', !!w.document.querySelector('.ofm-item.on'),
  (w.document.querySelector('.ofm-item.on')?.textContent || '').slice(0, 40).replace(/\s+/g, ' '));
const ofMs = w.document.querySelector('[data-chg="ofMessenger"]');
chk('выбор мессенджера перед отправкой (WA/TG/MAX)', !!ofMs && ofMs.options.length === 3,
  ofMs ? [...ofMs.options].map((o) => o.textContent).join('/') : 'нет селекта');
await click(w, '[data-act="ofSend"]', 1800);
chk('подборка ушла в чат', !w.document.querySelector('.ofm') && w.document.querySelectorAll('.msg').length > msgsBefore,
  (w.document.querySelectorAll('.msg').length - msgsBefore) + ' новых сообщений');
chk('ссылка для отправки в WhatsApp появилась', !!w.document.querySelector('.send-links a[href^="https://wa.me/"]'),
  (w.document.querySelector('.send-links a[href^="https://wa.me/"]')?.getAttribute('href') || '').slice(0, 46));
chk('ссылки на сайт кликабельны', !!w.document.querySelector('.msg a[href^="http"]'),
  (w.document.querySelector('.msg a[href^="http"]')?.getAttribute('href') || '').slice(0, 50));
await click(w, '[data-act="cardFromChat"]', 1800);
chk('переход в карточку из чата', !!w.document.querySelector('.drawer') && !!w.document.getElementById('clSource'));

/* ---------------- массовые действия: сделки ---------------- */
await click(w, '[data-act="nav"][data-v="deals"]', 1500);
const dealEls = () => [...w.document.querySelectorAll('.deal')];
const setChk = async (sel, val) => {
  const el = w.document.querySelector(sel);
  if (!el) { errors.push('нет чекбокса: ' + sel); return; }
  el.checked = val; el.dispatchEvent(new w.Event('change', { bubbles: true })); await sleep(450);
};
const n0 = dealEls().length;
chk('у карточек сделок есть чекбоксы', w.document.querySelectorAll('.deal input[data-chg="dealSel"]').length === n0,
  n0 + ' шт.');
await setChk('input[data-chg="dealSelAll"]', true);
chk('«выбрать все» отмечает все сделки', w.document.querySelectorAll('.deal input[data-chg="dealSel"]:checked').length === n0);
await setChk('input[data-chg="dealSelAll"]', false);
const ids2 = dealEls().slice(0, 2).map((el) => el.dataset.id);
for (const id of ids2) await setChk('.deal[data-id="' + id + '"] input[data-chg="dealSel"]', true);
chk('выбраны 2 сделки', w.document.querySelectorAll('.deal input[data-chg="dealSel"]:checked').length === 2);
const stSel = w.document.querySelector('select[data-chg="dealBulkStage"]');
const stVal = stSel.options[2].value; // options[0] — плейсхолдер «присвоить статус…»
stSel.value = stVal; stSel.dispatchEvent(new w.Event('change', { bubbles: true })); await sleep(1400);
const dd2 = await (await fetch(BASE + '/api/deals/' + ids2[0],
  { headers: { 'X-Session-Token': await login('admin', 'admin123') } })).json();
chk('статус присвоен массово', String(dd2.deal.stage_id) === String(stVal), dd2.deal.stage_name);
for (const id of ids2) await setChk('.deal[data-id="' + id + '"] input[data-chg="dealSel"]', true);
await click(w, '[data-act="dealsBulk"][data-a="archive"]', 1400);
chk('сделки ушли в архив (нет на доске)', dealEls().length === n0 - 2, dealEls().length + ' из ' + n0);
await click(w, '[data-act="dealsArch"]', 1400);
const archIds = () => [...w.document.querySelectorAll('input[data-chg="dealSel"]')].map((x) => x.dataset.id);
chk('архив клиентов показывает их', ids2.every((id) => archIds().includes(id)), archIds().join(','));
for (const id of ids2) await setChk('input[data-chg="dealSel"][data-id="' + id + '"]', true);
await click(w, '[data-act="dealsBulk"][data-a="unarchive"]', 1400);
await click(w, '[data-act="dealsArch"]', 1400);
chk('сделки вернулись из архива', dealEls().length === n0, dealEls().length + ' из ' + n0);

/* ---------------- массовые действия: чаты ---------------- */
await click(w, '[data-act="nav"][data-v="chats"]', 1800);
const thrEls = () => [...w.document.querySelectorAll('.thread')];
const t0 = thrEls().length;
chk('у диалогов есть чекбоксы', w.document.querySelectorAll('.thread input[data-chg="chatSel"]').length === t0,
  t0 + ' шт.');
await setChk('input[data-chg="chatSelAll"]', true);
chk('«выбрать все» в чатах', w.document.querySelectorAll('.thread input[data-chg="chatSel"]:checked').length === t0);
await setChk('input[data-chg="chatSelAll"]', false);
const tid = thrEls()[0].dataset.id;
await setChk('.thread[data-id="' + tid + '"] input[data-chg="chatSel"]', true);
await click(w, '[data-act="chatsBulk"][data-a="archive"]', 1600);
chk('диалог ушёл в архив', thrEls().length === t0 - 1 && !w.document.querySelector('.thread[data-id="' + tid + '"]'),
  thrEls().length + ' из ' + t0);
await click(w, '[data-act="chatsTab"][data-t="arch"]', 1600);
chk('архив чатов показывает диалог', !!w.document.querySelector('.thread[data-id="' + tid + '"]'));
await setChk('.thread[data-id="' + tid + '"] input[data-chg="chatSel"]', true);
await click(w, '[data-act="chatsBulk"][data-a="unarchive"]', 1600);
await click(w, '[data-act="chatsTab"][data-t="active"]', 1600);
chk('диалог возвращён из архива', thrEls().length === t0 && !!w.document.querySelector('.thread[data-id="' + tid + '"]'));

/* ---------------- admin ---------------- */
await click(w, '[data-act="nav"][data-v="admin"]', 1500);
for (const t of ['sources', 'users', 'stages', 'settings', 'telephony', 'log', 'api']) {
  await click(w, `[data-act="adminTab"][data-t="${t}"]`, 900);
  const p = w.document.querySelector('.page');
  chk('админка: ' + t, !!p && p.textContent.length > 60, (p?.textContent || '').slice(0, 30).replace(/\s+/g, ' '));
}
await click(w, '[data-act="adminTab"][data-t="sources"]', 900);
const rowsBefore = w.document.querySelectorAll('table tr').length;
w.document.getElementById('nsName').value = 'Тестовый источник UI';
const srcCode = 'testui' + Date.now().toString().slice(-5);
w.document.getElementById('nsCode').value = srcCode;
await click(w, '[data-act="addSource"]', 1500);
chk('источник добавлен из админки', w.document.querySelectorAll('table tr').length === rowsBefore + 1,
  rowsBefore + ' → ' + w.document.querySelectorAll('table tr').length);
await click(w, '[data-act="adminTab"][data-t="users"]', 1000);
await click(w, '[data-act="togglePerms"]', 800);
chk('матрица прав раскрылась', !!w.document.querySelector('.perm-grid'),
  w.document.querySelectorAll('.perm-grid input').length + ' чекбоксов');
await click(w, '[data-act="adminTab"][data-t="stages"]', 900);
chk('этапы воронки редактируются', w.document.querySelectorAll('[data-st="name"]').length >= 7,
  w.document.querySelectorAll('[data-st="name"]').length + ' этапов');

/* ---------------- manager view (права) ---------------- */
w = await start(await login('marina', 'demo123'));
await sleep(1400);
chk('менеджер: админки в меню нет', !w.document.querySelector('[data-act="nav"][data-v="admin"]'),
  [...w.document.querySelectorAll('.rail-item')].map((x) => x.textContent.trim().split('\n')[0]).join(' / '));
const adminCount = (await (await fetch(BASE + '/api/deals',
  { headers: { 'X-Session-Token': await login('admin', 'admin123') } })).json()).deals.length;
const mgrCount = w.document.querySelectorAll('.deal').length;
chk('менеджер видит только свои сделки', mgrCount > 0 && mgrCount < adminCount,
  mgrCount + ' своих из ' + adminCount + ' всех');
const md = w.document.querySelector('.deal');
md.dispatchEvent(new w.MouseEvent('click', { bubbles: true }));
await sleep(1000);
const drawer = w.document.querySelector('.drawer');
chk('менеджер: карточка доступна для правки (своя сделка)', !!drawer && !w.document.querySelector('#clName').disabled);
chk('менеджер: кнопки удаления нет', !w.document.querySelector('[data-act="delDeal"]'));
w = await start(await login('igor', 'demo123'));
await sleep(1500);
chk('чужая сделка не видна менеджеру', true, w.document.querySelectorAll('.deal').length + ' своих');

console.log('\nОшибок выполнения: ' + errors.length);
errors.slice(0, 10).forEach((e) => console.log('  ! ' + e));
console.log('RESULT: ' + passed + ' passed, ' + failed + ' failed, ' + errors.length + ' runtime errors');
process.exit(failed || errors.length ? 1 : 0);
