'use strict';
// Everything shown here is inserted as text, never as HTML: customers write
// the messages on this page.

const PLANS = { Starter: 1000, Growth: 3000 };
const DEFAULT_GUARDRAILS =
  'Never offer discounts. Never promise a delivery date or an appointment. Never give medical or legal advice.';
const app = document.getElementById('app');
let key = sessionStorage.getItem('adminKey');
let clients = [];

// ---------------------------------------------------------------- helpers

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (name === 'class') node.className = value;
    else if (name in node && !name.startsWith('aria')) node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.flat().filter(c => c !== null && c !== undefined && c !== false));
  return node;
}

let toastTimer;
function toast(text) {
  const box = document.getElementById('toast');
  box.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.textContent = ''; }, 5000);
}

async function api(path, { method = 'GET', json, form } = {}) {
  const headers = { apikey: key };
  if (json) headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch('/admin' + path, { method, headers, body: json ? JSON.stringify(json) : form });
  } catch {
    throw new Error('Could not reach the server. Check your connection and try again.');
  }
  const body = await response.json().catch(() => ({}));
  if (response.status === 401) { signOut(); throw new Error('That admin key was not accepted.'); }
  if (!response.ok) throw new Error(body.error || `The server answered with error ${response.status}.`);
  return body;
}

// Disables the button while work runs and shows any problem.
function run(work) {
  return async event => {
    event.preventDefault();
    const button = event.submitter || (event.currentTarget.tagName === 'BUTTON' ? event.currentTarget : null);
    if (button) button.disabled = true;
    try { await work(event); } catch (error) { toast(error.message); }
    if (button) button.disabled = false;
  };
}

const plural = (n, one, many = one + 's') => `${n.toLocaleString('en-IN')} ${n === 1 ? one : many}`;
const when = iso => new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
const phoneText = p => /^\d+$/.test(p || '') ? '+' + p : (p || 'Unknown number');

function status(client) {
  if (client.projectStatus !== 'active') return ['grey', 'Paused'];
  if (client.replyLimit !== null && client.replyLimit !== undefined && client.repliesThisMonth >= client.replyLimit)
    return ['red', 'Out of replies'];
  if (client.trialEndsAt) {
    const hours = (new Date(client.trialEndsAt) - Date.now()) / 36e5;
    if (hours <= 0) return ['red', 'Trial ended'];
    return ['amber', hours < 24 ? `Trial: ${plural(Math.ceil(hours), 'hour')} left` : `Trial: ${plural(Math.ceil(hours / 24), 'day')} left`];
  }
  if (!client.whatsapp) return ['grey', 'Setting up'];
  return ['green', 'Active'];
}
const pill = client => { const [colour, text] = status(client); return el('span', { class: `pill ${colour}` }, text); };

function replies(client) {
  const limit = client.replyLimit;
  const used = client.repliesThisMonth.toLocaleString('en-IN');
  if (limit === null || limit === undefined) return el('span', {}, `${plural(client.repliesThisMonth, 'reply', 'replies')} this month`);
  return el('span', {}, `${used} of ${limit.toLocaleString('en-IN')} replies`,
    el('progress', { max: Math.max(limit, 1), value: Math.min(client.repliesThisMonth, limit), 'aria-label': 'Replies used this month' }));
}

function field(name, label, { hint, area, ...props } = {}) {
  return el('label', {}, label, hint && el('span', { class: 'hint' }, hint),
    el(area ? 'textarea' : 'input', { name, ...props }));
}

function limitField(value) {
  const known = Object.entries(PLANS);
  const custom = value !== null && value !== undefined && !known.some(([, n]) => n === value);
  return el('label', {}, 'Monthly replies', el('select', { name: 'replyLimit' },
    known.map(([name, n]) => el('option', { value: n, selected: value === n }, `${name}: ${n.toLocaleString('en-IN')}`)),
    custom && el('option', { value, selected: true }, `Custom: ${value.toLocaleString('en-IN')}`),
    el('option', { value: '', selected: value === null || value === undefined }, 'No limit')));
}

function aiField(value) {
  return el('label', {}, 'AI', el('span', { class: 'hint' }, 'Free suits a trial: about 50 replies a day, shared by all free clients.'),
    el('select', { name: 'aiMode' },
      el('option', { value: 'free', selected: value === 'free' }, 'Free (Groq only)'),
      el('option', { value: 'standard', selected: value !== 'free' }, 'Standard (uses Gemini)')));
}

const values = form => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, typeof v === 'string' ? v.trim() : v]));

// ----------------------------------------------------------------- sign in

function signOut() {
  key = null;
  sessionStorage.removeItem('adminKey');
  document.querySelectorAll('dialog').forEach(d => d.remove());
  history.replaceState(null, '', location.pathname);
  showLogin();
}

function showLogin() {
  app.replaceChildren(el('main', {}, el('form', {
    class: 'card login',
    onsubmit: run(async event => {
      key = values(event.target).key;
      await loadClients();
      sessionStorage.setItem('adminKey', key);
      toast('');
      route();
    }),
  },
  el('img', { src: '/admin/dashboard/icon.png', alt: '' }),
  el('h1', {}, 'PageReply dashboard'),
  field('key', 'Admin key', { type: 'password', required: true, autocomplete: 'current-password', hint: 'Starts with sk_master_. It is forgotten when you close this tab.' }),
  el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Sign in')))));
}

function layout(...content) {
  app.replaceChildren(
    el('header', { class: 'top' }, el('div', {},
      el('img', { src: '/admin/dashboard/icon.png', alt: '' }), el('strong', {}, 'PageReply'),
      el('button', { class: 'link', onclick: signOut }, 'Sign out'))),
    el('main', {}, content));
}

// ----------------------------------------------------------------- clients

async function loadClients() { clients = (await api('/overview')).clients; }

function showClients() {
  const waiting = clients.reduce((n, c) => n + c.waitingQuestions, 0);
  layout(
    el('div', { class: 'bar' },
      el('div', {}, el('h1', {}, 'Clients'),
        clients.length > 0 && el('p', { class: 'muted' }, waiting
          ? `${plural(waiting, 'customer question is', 'customer questions are')} waiting for a person`
          : 'No customer questions are waiting')),
      el('button', { class: 'primary', onclick: addClient }, 'Add client')),
    clients.length
      ? el('ul', { class: 'clients' }, clients.map(c => el('li', {},
        el('button', { class: 'client', onclick: () => { location.hash = c.projectId; } },
          el('span', { class: 'name' }, c.projectName), el('span', {}, pill(c)), replies(c),
          el('span', { class: c.waitingQuestions ? '' : 'muted' }, c.waitingQuestions ? `${c.waitingQuestions} waiting` : 'None waiting')))))
      : el('div', { class: 'card' }, el('h2', {}, 'No clients yet'),
        el('p', { class: 'muted' }, 'Add your first client, upload their document, and try a few questions before connecting WhatsApp.')));
}

function addClient() {
  const dialog = el('dialog', { onclose: () => dialog.remove() }, el('form', {
    onsubmit: run(async event => {
      const v = values(event.target);
      const body = {
        projectName: v.name,
        projectInstruction: `You are the WhatsApp assistant of ${v.name}. ${v.about}`,
        projectGuardrails: v.guardrails, buttons: [],
        replyLimit: v.replyLimit ? Number(v.replyLimit) : null, aiMode: v.aiMode,
      };
      if (v.staffPhone) body.staffAlert = { phone: v.staffPhone };
      const created = await api('/project', { method: 'POST', json: body });
      await loadClients();
      dialog.close();
      location.hash = created.projectId;
    }),
  },
  el('h2', {}, 'Add client'),
  field('name', 'Business name', { required: true, maxLength: 100 }),
  field('about', 'What the business does', { area: true, required: true, hint: 'One or two sentences, with the area. Example: A pump shop in Ranigunj, Secunderabad.' }),
  field('guardrails', 'What the assistant must not do', { area: true, required: true, value: DEFAULT_GUARDRAILS }),
  el('div', { class: 'row' }, limitField(PLANS.Starter),
    field('staffPhone', 'Staff WhatsApp number', { type: 'tel', placeholder: '919876543210' })),
  el('p', { class: 'hint' }, 'Staff get the questions the assistant cannot answer. Include the country code. You can add it later.'),
  aiField('free'),
  el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Add client'),
    el('button', { type: 'button', onclick: () => dialog.close() }, 'Cancel'))));
  document.body.append(dialog);
  dialog.showModal();
}

// -------------------------------------------------------------- one client

const TABS = { waiting: 'Waiting', try: 'Try it', documents: 'Documents', chats: 'Chats', settings: 'Settings' };

async function showClient(client, tab) {
  const id = client.projectId;
  const update = async (changes, message) => {
    await api(`/project/${id}`, { method: 'PATCH', json: changes });
    await loadClients();
    toast(message);
    route();
  };
  const paused = client.projectStatus !== 'active';
  const onTrial = Boolean(client.trialEndsAt);
  const body = el('div', { role: 'tabpanel' }, el('p', { class: 'muted' }, 'Loading…'));
  const ready = client.documentCount > 0 && client.whatsapp && client.staffAlert;

  layout(
    el('button', { class: 'link', onclick: () => { location.hash = ''; } }, '← All clients'),
    el('div', { class: 'bar' },
      el('div', {}, el('h1', {}, client.projectName), el('p', {}, pill(client), ' ', el('span', { class: 'muted' }, replies(client)))),
      el('div', { class: 'actions' },
        !paused && !onTrial && el('button', {
          onclick: run(() => confirm3Days(client) && update({ trialDays: 3 }, 'The 3-day trial has started')) }, 'Start 3-day trial'),
        !paused && onTrial && el('button', { class: 'primary',
          onclick: run(() => update({ trialDays: null, aiMode: 'standard' }, 'Moved to a paid plan with the standard AI')) }, 'Client has paid'),
        el('button', { onclick: run(() => update({ projectStatus: paused ? 'active' : 'inactive' }, paused ? 'Replies are on' : 'Replies are off')) },
          paused ? 'Resume replies' : 'Pause replies'))),
    !ready && el('section', { class: 'card' }, el('h2', {}, 'Before going live'), el('ul', { class: 'steps' },
      el('li', { class: client.documentCount ? 'done' : '' }, 'Upload the client’s document'),
      el('li', { class: client.staffAlert ? 'done' : '' }, 'Add a staff number for alerts'),
      el('li', { class: client.whatsapp ? 'done' : '' }, 'Connect the WhatsApp number'))),
    el('div', { class: 'tabs', role: 'tablist' }, Object.entries(TABS).map(([name, text]) =>
      el('button', { role: 'tab', 'aria-selected': String(name === tab), onclick: () => { location.hash = `${id}/${name}`; } },
        name === 'waiting' && client.waitingQuestions ? `${text} (${client.waitingQuestions})` : text))),
    body);

  try {
    const content = await { waiting: tabWaiting, try: tabTry, documents: tabDocuments, chats: tabChats, settings: tabSettings }[tab](client, update);
    body.replaceChildren(...[content].flat());
  } catch (error) {
    body.replaceChildren(el('p', { class: 'error' }, error.message));
  }
}

// A trial begun before the client is reachable wastes their three days.
function confirm3Days(client) {
  if (client.whatsapp && client.documentCount) return true;
  toast('Upload a document and connect WhatsApp first, so the client gets all three days.');
  return false;
}

async function tabWaiting(client) {
  const { handoffs } = await api(`/project/${client.projectId}/handoffs`);
  if (!handoffs.length) return el('div', { class: 'card muted' }, 'Nothing is waiting. Questions the assistant cannot answer appear here.');
  const reasons = { unanswered: 'Not in the documents', error: 'Technical problem', trial_ended: 'Trial had ended', limit_reached: 'Out of replies' };
  const alerts = { sent: 'Staff alerted', failed: 'Staff alert not delivered', not_configured: 'No staff number set' };
  return el('div', { class: 'card' }, handoffs.map(h => el('div', { class: 'item' },
    el('div', {}, el('strong', {}, h.question),
      el('p', { class: 'small muted' }, [h.customerName, phoneText(h.customer), when(h.createdAt)].filter(Boolean).join(' · ')),
      el('p', { class: h.alertStatus === 'sent' ? 'small muted' : 'small error' }, `${reasons[h.reason] || h.reason} · ${alerts[h.alertStatus] || h.alertStatus}`)),
    el('button', { onclick: run(async () => {
      await api(`/project/${client.projectId}/handoffs/${h.handoffId}/close`, { method: 'POST', json: {} });
      await loadClients(); route();
    }) }, 'Mark handled'))));
}

function tabTry(client) {
  const chatId = crypto.getRandomValues(new Uint32Array(3)).join('');
  const list = el('div', { class: 'messages', 'aria-live': 'polite' });
  const input = el('input', { name: 'question', required: true, maxLength: 1000, autocomplete: 'off', 'aria-label': 'Question', placeholder: 'Ask as a customer would, in any language' });
  return el('div', { class: 'card' },
    el('p', { class: 'muted' }, 'Test questions don’t use the client’s replies or alert their staff.'), el('br'),
    list, el('form', { class: 'ask', onsubmit: run(async () => {
      const question = input.value.trim();
      if (!question) return;
      input.value = '';
      const waiting = el('div', { class: 'message assistant muted' }, 'Thinking…');
      list.append(el('div', { class: 'message customer' }, question), waiting);
      try {
        const r = await api(`/project/${client.projectId}/ask`, { method: 'POST', json: { question, chatId } });
        waiting.replaceWith(el('div', { class: 'message assistant' }, r.answer,
          !r.answered && el('span', { class: 'note' }, 'Not in the documents. Staff would be alerted.')));
      } catch (error) { waiting.remove(); input.value = question; throw error; }
      input.focus();
    }) }, input, el('button', { class: 'primary' }, 'Ask')));
}

async function tabDocuments(client) {
  const base = `/project/${client.projectId}/documents`;
  const { documents } = await api(base);
  const refresh = async message => { await loadClients(); toast(message); route(); };
  const uploader = el('input', { type: 'file', hidden: true, accept: '.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg,.webp,.tiff,.bmp',
    onchange: async () => {
      if (!uploader.files.length) return;
      const file = uploader.files[0];
      if (file.size > 25 * 1024 * 1024) { toast('That file is over 25 MB.'); return; }
      const form = new FormData();
      form.append('file', file);
      button.disabled = true;
      button.textContent = 'Uploading…';
      try {
        const r = await api(base, { method: 'POST', form });
        await refresh(r.documents_replaced ? `${file.name} replaced the old version` : `${file.name} is uploaded`);
      } catch (error) { toast(error.message); button.disabled = false; button.textContent = 'Upload document'; }
      uploader.value = '';
    } });
  const button = el('button', { class: 'primary', onclick: () => uploader.click() }, 'Upload document');
  return [el('div', { class: 'card' },
    documents.length ? documents.map(d => el('div', { class: 'item' },
      el('div', {}, el('strong', {}, d.fileName), el('p', { class: 'small muted' }, d.pages ? plural(d.pages, 'page') : 'Uploaded')),
      deleteButton(async () => {
        await api(`${base}/${d.documentId}`, { method: 'DELETE' });
        await refresh(`${d.fileName} is deleted`);
      })))
      : el('p', { class: 'muted' }, 'No documents yet. The assistant can only answer from what you upload.')),
  el('div', { class: 'actions' }, button, uploader),
  el('p', { class: 'hint' }, 'PDF, Word, Excel, PowerPoint or a photo, up to 25 MB. A file with the same name replaces the old version.')];
}

// Asks for a second press instead of opening a pop-up.
function deleteButton(work) {
  let armed = false;
  const button = el('button', { class: 'danger', onclick: event => {
    if (armed) return run(work)(event);
    armed = true;
    button.textContent = 'Press again to delete';
    setTimeout(() => { armed = false; button.textContent = 'Delete'; }, 4000);
  } }, 'Delete');
  return button;
}

async function tabChats(client) {
  const { chats } = await api(`/project/${client.projectId}/chats`);
  if (!chats.length) return el('div', { class: 'card muted' }, 'No customer chats yet.');
  return el('div', { class: 'card' }, chats.map(chat => el('details', {},
    el('summary', {}, el('strong', {}, phoneText(chat.customer)), ' ',
      el('span', { class: 'muted small' }, `${when(chat.updatedAt)} · ${chat.messages[chat.messages.length - 1].text.slice(0, 70)}`)),
    el('div', { class: 'messages' }, chat.messages.map(m => el('div', { class: `message ${m.from}` }, m.text))))));
}

function tabSettings(client, update) {
  const wa = client.whatsapp || {}, alert = client.staffAlert || {};
  return [
    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      return update({ projectName: v.name, projectInstruction: v.instruction, projectGuardrails: v.guardrails,
        replyLimit: v.replyLimit ? Number(v.replyLimit) : null, aiMode: v.aiMode }, 'Assistant saved');
    }) },
    el('h2', {}, 'Assistant'),
    el('div', { class: 'row' }, field('name', 'Business name', { required: true, value: client.projectName }), limitField(client.replyLimit)),
    aiField(client.aiMode),
    field('instruction', 'Who the assistant is', { area: true, required: true, value: client.projectInstruction }),
    field('guardrails', 'What it must not do', { area: true, value: client.projectGuardrails }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save assistant'))),

    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      if (!v.phoneNumberId) return update({ whatsapp: null }, 'WhatsApp is disconnected');
      return update({ whatsapp: { phoneNumberId: v.phoneNumberId, accessToken: v.accessToken || undefined } }, 'WhatsApp saved');
    }) },
    el('h2', {}, 'WhatsApp'),
    field('phoneNumberId', 'Phone number ID', { value: wa.phoneNumberId || '', inputMode: 'numeric', pattern: '[0-9]*', hint: 'From the Meta app, under WhatsApp → API setup. It is not the phone number. Leave it empty to disconnect.' }),
    field('accessToken', 'Access token', { type: 'password', autocomplete: 'off', placeholder: wa.hasOwnAccessToken ? 'Saved. Type to replace it' : '', hint: 'Only if this client has their own. Otherwise the server’s token is used.' }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save WhatsApp'))),

    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      if (!v.phone) return update({ staffAlert: null }, 'Staff alerts are off');
      return update({ staffAlert: { phone: v.phone, templateName: v.template || null, templateLanguage: alert.templateLanguage || 'en' } }, 'Staff alerts saved');
    }) },
    el('h2', {}, 'Staff alerts'),
    el('div', { class: 'row' },
      field('phone', 'Staff WhatsApp number', { type: 'tel', value: alert.phone || '', hint: 'With country code. Leave it empty to turn alerts off.' }),
      field('template', 'Approved template name', { value: alert.templateName || '', hint: 'Without one, staff must message the business number every day.' })),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save staff alerts'))),
  ];
}

// ------------------------------------------------------------------- start

function route() {
  if (!key) return showLogin();
  const [id, tab] = location.hash.slice(1).split('/');
  const client = clients.find(c => c.projectId === id);
  document.title = client ? `${client.projectName} · PageReply` : 'PageReply dashboard';
  if (client) {
    // The chosen tab goes in the address, so saving or uploading stays on it.
    const shown = TABS[tab] ? tab : client.documentCount ? 'waiting' : 'documents';
    history.replaceState(null, '', `#${id}/${shown}`);
    return showClient(client, shown);
  }
  return showClients();
}

window.addEventListener('hashchange', route);
if (key) loadClients().then(route).catch(error => { if (key) { layout(el('p', { class: 'error' }, error.message)); } else toast(error.message); });
else showLogin();
