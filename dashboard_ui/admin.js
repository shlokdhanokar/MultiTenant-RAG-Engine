// The owner's CRM: today's work, leads, and every client.
import { bare, card, chatsView, choice, client, copy, day, daysUntil, deleteButton, documentsView, el, empty, field, fill,
  heading, number, openDialog, phoneText, pill, plural, questionsView, replies, run, shell, status, tile, toast, today,
  tryView, values, waLink } from './common.js';

const ICON = '/admin/dashboard/icon.png';
const PLANS = { Starter: 1000, Growth: 3000 };
const DEFAULT_GUARDRAILS =
  'Never offer discounts. Never promise a delivery date or an appointment. Never give medical or legal advice.';
const TABS = { waiting: 'Waiting', try: 'Try it', documents: 'Documents', chats: 'Chats', account: 'Account', settings: 'Settings' };
const CLOSED = ['Won', 'Not now'];

let key = sessionStorage.getItem('adminKey');
let clients = [], leads = [], stages = [], received = 0;
let leadFilter = { stage: '', text: '' };
const api = client('/admin', () => ({ apikey: key }), () => signOut());

async function load() {
  const [overview, list] = await Promise.all([api('/overview'), api('/leads')]);
  ({ clients, receivedThisMonth: received } = overview);
  ({ leads, stages } = list);
}
const refresh = async message => { await load(); if (message) toast(message); route(); };
const open = hash => () => { location.hash = hash; };
const rupees = n => '₹' + number(n);

// ----------------------------------------------------------------- sign in

function signOut() {
  key = null;
  sessionStorage.removeItem('adminKey');
  document.querySelectorAll('dialog').forEach(d => d.remove());
  history.replaceState(null, '', location.pathname);
  showLogin();
}

function showLogin() {
  bare(el('form', { class: 'card login', onsubmit: run(async event => {
    key = values(event.target).key;
    try { await load(); } catch (error) { throw key ? error : new Error('That admin key was not accepted.'); }
    sessionStorage.setItem('adminKey', key);
    toast('');
    route();
  }) },
  el('img', { src: ICON, alt: '' }), el('h1', {}, 'PageReply CRM'),
  el('p', { class: 'muted' }, 'For the owner. Clients sign in at ', el('a', { href: '/portal/' }, 'their own page'), '.'),
  field('key', 'Admin key', { type: 'password', required: true, autocomplete: 'current-password', hint: 'Starts with sk_master_. It is forgotten when you close this tab.' }),
  el('div', { class: 'actions' }, el('button', { class: 'primary wide' }, 'Sign in'))));
}

// -------------------------------------------------------------------- home

function todo() {
  const items = [];
  const add = (rank, colour, title, text, hash) => items.push({ rank, colour, title, text, hash });
  for (const c of clients) {
    const at = tab => `client/${c.projectId}/${tab}`;
    if (c.waitingQuestions) add(1, 'amber', c.projectName, `${plural(c.waitingQuestions, 'question is', 'questions are')} waiting`, at('waiting'));
    if (c.projectStatus !== 'active') continue;
    const [colour, text] = status(c);
    if (colour === 'red') add(0, 'red', c.projectName, text, at('account'));
    else if (c.trialEndsAt && new Date(c.trialEndsAt) - Date.now() < 48 * 36e5) add(2, 'amber', c.projectName, `${text}. Ask how it is going`, at('account'));
    const due = c.crm && c.crm.nextPaymentDue;
    if (due && !c.trialEndsAt && daysUntil(due) <= 3)
      add(daysUntil(due) < 0 ? 0 : 2, daysUntil(due) < 0 ? 'red' : 'amber', c.projectName, daysUntil(due) < 0 ? `Payment was due on ${day(due)}` : `Payment is due on ${day(due)}`, at('account'));
  }
  for (const l of leads)
    if (l.nextDate && !CLOSED.includes(l.stage) && daysUntil(l.nextDate) <= 0)
      add(3, 'grey', l.business, `Follow up: ${daysUntil(l.nextDate) === 0 ? 'today' : 'was due ' + day(l.nextDate)}`, `leads/${l.leadId}`);
  return items.sort((a, b) => a.rank - b.rank);
}

function showHome() {
  const items = todo();
  const live = clients.filter(c => status(c)[1] === 'Active').length;
  const trial = clients.filter(c => status(c)[1].startsWith('Trial:')).length;
  const openLeads = leads.filter(l => !CLOSED.includes(l.stage)).length;
  frame('home', heading('Today', new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })),
    el('div', { class: 'tiles' },
      tile('Active clients', number(live), trial ? `${trial} on trial` : 'None on trial', open('clients')),
      tile('Received this month', rupees(received), 'From recorded payments'),
      tile('Questions waiting', number(clients.reduce((n, c) => n + c.waitingQuestions, 0)), 'Across all clients', open('clients')),
      tile('Open leads', number(openLeads), `${leads.filter(l => l.stage === 'Won').length} won`, open('leads'))),
    el('h2', { class: 'section' }, 'Needs your attention'),
    items.length
      ? card(null, items.map(i => el('a', { class: 'item row-link', href: '#' + i.hash },
        el('span', {}, el('strong', {}, i.title)), el('span', { class: `pill ${i.colour}` }, i.text))))
      : empty('All clear', clients.length || leads.length ? 'No questions, payments or follow-ups are due.' : 'Start by adding your leads or your first client.',
        !clients.length && !leads.length && el('div', { class: 'actions' }, el('button', { class: 'primary', onclick: open('leads') }, 'Go to leads'), el('button', { onclick: addClient }, 'Add client'))));
}

// ------------------------------------------------------------------- leads

const STAGE_COLOUR = { Won: 'green', Trial: 'green', Interested: 'amber', 'Details sent': 'amber' };

function showLeads() {
  const rows = el('ul', { class: 'list' });
  const draw = () => {
    const words = leadFilter.text.toLowerCase();
    const found = leads.filter(l => (!leadFilter.stage || l.stage === leadFilter.stage)
      && (!words || [l.business, l.businessType, l.area, l.phone].join(' ').toLowerCase().includes(words)));
    rows.replaceChildren(...found.map(l => el('li', {}, el('button', { class: 'line lead', onclick: () => editLead(l) },
      el('span', {}, el('span', { class: 'name' }, l.business), el('span', { class: 'small muted block' }, [l.businessType, l.area].filter(Boolean).join(' · '))),
      el('span', {}, el('span', { class: `pill ${STAGE_COLOUR[l.stage] || 'grey'}` }, l.stage)),
      el('span', { class: 'muted' }, l.phone || 'No phone'),
      el('span', { class: l.nextDate && daysUntil(l.nextDate) <= 0 && !CLOSED.includes(l.stage) ? 'error' : 'muted' }, l.nextDate ? day(l.nextDate) : 'No next date')))));
    if (!found.length) rows.append(el('li', { class: 'card muted' }, 'No leads match.'));
    chips.replaceChildren(...['', ...stages].map(s => el('button', { class: 'chip', 'aria-pressed': String(leadFilter.stage === s),
      onclick: () => { leadFilter.stage = s; draw(); } }, `${s || 'All'} ${s ? leads.filter(l => l.stage === s).length : leads.length}`)));
  };
  const chips = el('div', { class: 'chips', role: 'group', 'aria-label': 'Stage' });
  const picker = el('input', { type: 'file', hidden: true, accept: '.xlsx', onchange: async () => {
    if (!picker.files[0]) return;
    const form = new FormData();
    form.append('file', picker.files[0]);
    picker.value = '';
    try {
      const { added } = await api('/leads/import', { method: 'POST', form });
      await refresh(added ? `${plural(added, 'lead')} added` : 'Every business in that sheet is already here');
    } catch (error) { toast(error.message); }
  } });
  const actions = [el('button', { onclick: () => picker.click() }, 'Import Excel'), picker,
    el('button', { class: 'primary', onclick: () => editLead(null) }, 'Add lead')];
  if (!leads.length) {
    frame('leads', heading('Leads', 'Businesses you want as clients', actions),
      empty('No leads yet', 'Import your lead sheet, or add a business by hand.'));
    return;
  }
  frame('leads', heading('Leads', 'Businesses you want as clients', actions), chips,
    el('input', { type: 'search', class: 'search', 'aria-label': 'Search leads', placeholder: 'Search name, type, area or phone', value: leadFilter.text,
      oninput: event => { leadFilter.text = event.target.value; draw(); } }), rows);
  draw();
}

function editLead(lead) {
  const l = lead || { stage: stages[0], agreed: false };
  const dialog = openDialog(lead ? l.business : 'Add lead', [
    lead && el('div', { class: 'actions' },
      l.phone && el('a', { class: 'button', href: 'tel:' + l.phone.replace(/[^\d+]/g, '') }, 'Call'),
      l.agreed && waLink(l.phone, 'WhatsApp', l.message),
      l.message && el('button', { type: 'button', onclick: () => copy(l.message) }, 'Copy message'),
      !CLOSED.includes(l.stage) && el('button', { type: 'button', onclick: () => { dialog.close(); addClient(l); } }, 'Make client')),
    lead && !l.agreed && l.message && el('p', { class: 'hint' }, 'The WhatsApp button appears once they have agreed to a message.'),
    l.helps && el('p', { class: 'callout' }, l.helps),
    field('business', 'Business name', { required: true, maxLength: 200, value: l.business || '' }),
    el('div', { class: 'row' }, field('businessType', 'Type', { value: l.businessType || '' }), field('area', 'Area', { value: l.area || '' }),
      field('phone', 'Phone', { type: 'tel', value: l.phone || '' }), choice('stage', 'Stage', stages, l.stage),
      field('nextDate', 'Next follow-up', { type: 'date', value: l.nextDate || '' }),
      choice('agreed', 'Agreed to WhatsApp?', [['', 'Not yet'], ['yes', 'Yes']], l.agreed ? 'yes' : '')),
    field('notes', 'Notes', { area: true, value: l.notes || '' }),
    lead && el('div', { class: 'actions' }, deleteButton(async () => {
      await api(`/leads/${l.leadId}`, { method: 'DELETE' }); dialog.close(); await refresh('Lead deleted');
    }, 'Delete lead')),
  ], lead ? 'Save' : 'Add lead', async v => {
    const json = { ...v, agreed: v.agreed === 'yes' };
    await api(lead ? `/leads/${l.leadId}` : '/leads', { method: lead ? 'PATCH' : 'POST', json });
    dialog.close();
    await refresh(lead ? 'Lead saved' : 'Lead added');
  });
}

// ----------------------------------------------------------------- clients

function limitField(value) {
  const known = Object.entries(PLANS).map(([name, n]) => [String(n), `${name}: ${number(n)}`]);
  const now = value === null || value === undefined ? '' : String(value);
  if (now && !known.some(([n]) => n === now)) known.push([now, `Custom: ${number(value)}`]);
  return choice('replyLimit', 'Monthly replies', [...known, ['', 'No limit']], now);
}
const aiField = value => choice('aiMode', 'AI', [['free', 'Free (Groq only)'], ['standard', 'Standard (uses Gemini)']], value || 'standard',
  'Free suits a trial: 50 to 100 replies a day, shared by all free clients.');

function showClients() {
  frame('clients', heading('Clients', clients.length ? plural(clients.length, 'business', 'businesses') : null,
    el('button', { class: 'primary', onclick: () => addClient() }, 'Add client')),
  clients.length
    ? el('ul', { class: 'list' }, clients.map(c => {
      const due = c.crm && c.crm.nextPaymentDue;
      return el('li', {}, el('button', { class: 'line', onclick: open('client/' + c.projectId) },
        el('span', {}, el('span', { class: 'name' }, c.projectName), el('span', { class: 'small muted block' }, due && !c.trialEndsAt ? `Next payment ${day(due)}` : (c.crm && c.crm.area) || 'No payment yet')),
        el('span', {}, pill(c)), replies(c),
        el('span', { class: c.waitingQuestions ? '' : 'muted' }, c.waitingQuestions ? `${c.waitingQuestions} waiting` : 'None waiting')));
    }))
    : empty('No clients yet', 'Add your first client, upload their document, and try a few questions before connecting WhatsApp.'));
}

function addClient(lead) {
  const from = lead && lead.leadId ? lead : null;
  const dialog = openDialog(from ? `Make ${from.business} a client` : 'Add client', [
    field('name', 'Business name', { required: true, maxLength: 100, value: from ? from.business : '' }),
    field('about', 'What the business does', { area: true, required: true, value: from ? [from.businessType, from.area].filter(Boolean).join(' in ') + '.' : '', hint: 'One or two sentences, with the area. Example: A pump shop in Ranigunj, Secunderabad.' }),
    field('guardrails', 'What the assistant must not do', { area: true, required: true, value: DEFAULT_GUARDRAILS }),
    el('div', { class: 'row' }, limitField(from && PLANS[from.plan] ? PLANS[from.plan] : PLANS.Starter),
      field('staffPhone', 'Staff WhatsApp number', { type: 'tel', placeholder: '98765 43210' })),
    el('p', { class: 'hint' }, 'Staff get the questions the assistant cannot answer. You can add the number later.'),
    aiField('free'),
  ], 'Add client', async v => {
    const json = {
      projectName: v.name, projectInstruction: `You are the WhatsApp assistant of ${v.name}. ${v.about}`,
      projectGuardrails: v.guardrails, buttons: [], replyLimit: v.replyLimit ? Number(v.replyLimit) : null, aiMode: v.aiMode,
    };
    if (v.staffPhone) json.staffAlert = { phone: v.staffPhone };
    const { projectId } = await api('/project', { method: 'POST', json });
    if (from) {
      await api(`/project/${projectId}/account`, { method: 'PATCH', json: { contactPhone: from.phone, businessType: from.businessType, area: from.area, notes: from.notes } });
      await api(`/leads/${from.leadId}`, { method: 'PATCH', json: { stage: 'Trial' } });
    }
    await load();
    dialog.close();
    location.hash = `client/${projectId}`;
  });
}

// -------------------------------------------------------------- one client

function showClient(c, tab) {
  const id = c.projectId;
  const update = async (changes, message) => { await api(`/project/${id}`, { method: 'PATCH', json: changes }); await refresh(message); };
  const paused = c.projectStatus !== 'active';
  const box = el('div', { role: 'tabpanel' });
  const steps = [[c.documentCount, 'Upload the client’s document'], [c.staffAlert, 'Add a staff number for alerts'], [c.whatsapp, 'Connect the WhatsApp number']];

  frame('clients', el('a', { class: 'back', href: '#clients' }, '← All clients'),
    el('div', { class: 'bar' },
      el('div', {}, el('h1', {}, c.projectName), el('div', { class: 'under' }, pill(c), el('span', { class: 'muted' }, replies(c)))),
      el('div', { class: 'actions' },
        !paused && !c.trialEndsAt && !(c.crm && c.crm.nextPaymentDue) && el('button', { onclick: run(async () => {
          // A trial begun before the client is reachable wastes their three days.
          if (!c.whatsapp || !c.documentCount) return toast('Upload a document and connect WhatsApp first, so the client gets all three days.');
          await update({ trialDays: 3 }, 'The 3-day trial has started');
        }) }, 'Start 3-day trial'),
        !paused && el('button', { class: c.trialEndsAt ? 'primary' : '', onclick: () => recordPayment(c) }, 'Record payment'),
        el('button', { onclick: run(() => update({ projectStatus: paused ? 'active' : 'inactive' }, paused ? 'Replies are on' : 'Replies are off')) },
          paused ? 'Resume replies' : 'Pause replies'))),
    steps.some(([done]) => !done) && card('Before going live', el('ul', { class: 'steps' }, steps.map(([done, text]) => el('li', { class: done ? 'done' : '' }, text)))),
    el('div', { class: 'tabs', role: 'tablist' }, Object.entries(TABS).map(([name, text]) =>
      el('button', { role: 'tab', 'aria-selected': String(name === tab), onclick: open(`client/${id}/${name}`) },
        name === 'waiting' && c.waitingQuestions ? `${text} (${c.waitingQuestions})` : text))),
    box);

  fill(box, {
    waiting: async () => questionsView((await api(`/project/${id}/handoffs`)).handoffs, async h => {
      await api(`/project/${id}/handoffs/${h.handoffId}/close`, { method: 'POST', json: {} });
      await refresh('Marked as handled');
    }),
    try: async () => tryView(api, `/project/${id}/ask`, 'Test questions don’t use the client’s replies or alert their staff.'),
    documents: async () => documentsView(api, `/project/${id}/documents`, (await api(`/project/${id}/documents`)).documents, refresh),
    chats: async () => chatsView((await api(`/project/${id}/chats`)).chats),
    account: () => accountTab(c),
    settings: async () => settingsTab(c, update),
  }[tab]);
}

function recordPayment(c) {
  const last = c.crm && c.crm.nextPaymentDue;
  const dialog = openDialog('Record payment', [
    el('p', { class: 'muted' }, last ? `The next due date moves on by one month from ${day(last)}, or from the payment date if that is later.` : 'This ends the trial. The next payment falls due one month later.'),
    el('div', { class: 'row' }, field('amount', 'Amount in rupees', { type: 'number', min: 1, step: 1, required: true, inputMode: 'numeric' }),
      field('paidOn', 'Paid on', { type: 'date', required: true, value: today(), max: today() }),
      choice('method', 'Paid by', ['UPI', 'Bank transfer', 'Cash', 'Other'], 'UPI'),
      choice('aiMode', 'AI from now on', [['standard', 'Standard (uses Gemini)'], ['free', 'Free (Groq only)']], last ? c.aiMode || 'standard' : 'standard')),
    el('p', { class: 'hint' }, 'Turn on billing for your Gemini key before choosing Standard. Without it, customers’ messages go to Google’s free tier.'),
  ], 'Save payment', async v => {
    const r = await api(`/project/${c.projectId}/payments`, { method: 'POST', json: { ...v, amount: Number(v.amount) } });
    dialog.close();
    await refresh(`Payment saved. The next one is due on ${day(r.nextPaymentDue)}`);
  });
}

async function accountTab(c) {
  const path = `/project/${c.projectId}`;
  const { account: a, payments, logins } = await api(`${path}/account`);
  return [
    card('Client login', el('p', { class: 'muted' }, 'Lets the client see their own questions, chats, documents and plan. They never see your notes or AI settings.'),
      logins.map(l => el('div', { class: 'item' },
        el('div', {}, el('strong', {}, l.name || phoneText(l.phone)), el('p', { class: 'small muted' },
          [l.name && phoneText(l.phone), l.active ? (l.lastLoginAt ? `Last signed in ${new Date(l.lastLoginAt).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}` : 'Password set') : 'Has not used the link yet'].filter(Boolean).join(' · '))),
        el('div', { class: 'actions' }, el('button', { onclick: run(() => makeLogin(c, l.phone, l.name)) }, 'New link'),
          deleteButton(async () => { await api(`${path}/logins/${l.phone}`, { method: 'DELETE' }); await refresh('Login removed'); }, 'Remove')))),
      el('div', { class: 'actions' }, el('button', { onclick: () => {
        const dialog = openDialog('Create client login', [
          field('name', 'Person’s name', { required: true, maxLength: 100, value: logins.length ? '' : a.contactName || '' }),
          field('phone', 'Phone number', { type: 'tel', required: true, value: logins.length ? '' : a.contactPhone || '', hint: 'They sign in with this number.' }),
        ], 'Create login', async v => { await makeLogin(c, v.phone, v.name, dialog); });
      } }, logins.length ? 'Add another person' : 'Create login'))),

    card('Payments', payments.length
      ? payments.map(p => el('div', { class: 'item' }, el('div', {}, el('strong', {}, rupees(p.amount)), el('p', { class: 'small muted' }, `${day(p.paidOn)} · ${p.method}`)),
        p === payments[0] && deleteButton(async () => { await api(`${path}/payments/${p.paymentId}`, { method: 'DELETE' }); await refresh('Payment deleted'); })))
      : el('p', { class: 'muted' }, 'No payments recorded. When the money arrives, press Record payment.')),

    el('form', { class: 'card', onsubmit: run(async event => {
      await api(`${path}/account`, { method: 'PATCH', json: values(event.target) });
      await refresh('Contact and notes saved');
    }) }, el('h2', {}, 'Contact and notes'),
    el('div', { class: 'row' }, field('contactName', 'Contact person', { value: a.contactName || '' }), field('contactPhone', 'Phone', { type: 'tel', value: a.contactPhone || '' }),
      field('businessType', 'Type of business', { value: a.businessType || '' }), field('area', 'Area', { value: a.area || '' }),
      field('nextPaymentDue', 'Next payment due', { type: 'date', value: a.nextPaymentDue || '' })),
    field('notes', 'Private notes', { area: true, value: a.notes || '', hint: 'Only you can see these.' }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save'))),
  ];
}

async function makeLogin(c, phone, name, previous) {
  const { token, days } = await api(`/project/${c.projectId}/logins`, { method: 'POST', json: { phone, name } });
  const link = `${location.origin}/portal/#setup=${token}`;
  const text = `Hello ${name || ''}`.trim() + `. This is your PageReply login for ${c.projectName}. Open the link and choose a password: ${link}\nIt works once, for ${days} days.`;
  if (previous) previous.close();
  await refresh();
  openDialog('Send this link', [
    el('p', { class: 'muted' }, `It works once, for ${days} days, and is shown only now. Anyone with the link can open this client’s page, so send it only to them.`),
    el('p', { class: 'callout' }, link),
    el('div', { class: 'actions' }, waLink(phone, 'Send on WhatsApp', text), el('button', { type: 'button', onclick: () => copy(link) }, 'Copy link')),
  ]);
}

function settingsTab(c, update) {
  const wa = c.whatsapp || {}, alert = c.staffAlert || {};
  return [
    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      return update({ projectName: v.name, projectInstruction: v.instruction, projectGuardrails: v.guardrails,
        replyLimit: v.replyLimit ? Number(v.replyLimit) : null, aiMode: v.aiMode }, 'Assistant saved');
    }) }, el('h2', {}, 'Assistant'),
    el('div', { class: 'row' }, field('name', 'Business name', { required: true, value: c.projectName }), limitField(c.replyLimit)),
    aiField(c.aiMode),
    field('instruction', 'Who the assistant is', { area: true, required: true, value: c.projectInstruction }),
    field('guardrails', 'What it must not do', { area: true, value: c.projectGuardrails }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save assistant'))),

    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      if (!v.phoneNumberId) return update({ whatsapp: null }, 'WhatsApp is disconnected');
      return update({ whatsapp: { phoneNumberId: v.phoneNumberId, accessToken: v.accessToken || undefined } }, 'WhatsApp saved');
    }) }, el('h2', {}, 'WhatsApp'),
    field('phoneNumberId', 'Phone number ID', { value: wa.phoneNumberId || '', inputMode: 'numeric', pattern: '[0-9]*', hint: 'From the Meta app, under WhatsApp → API setup. It is not the phone number. Leave it empty to disconnect.' }),
    field('accessToken', 'Access token', { type: 'password', autocomplete: 'off', placeholder: wa.hasOwnAccessToken ? 'Saved. Type to replace it' : '', hint: 'Only if this client has their own. Otherwise the server’s token is used.' }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save WhatsApp'))),

    el('form', { class: 'card', onsubmit: run(event => {
      const v = values(event.target);
      if (!v.phone) return update({ staffAlert: null }, 'Staff alerts are off');
      return update({ staffAlert: { phone: v.phone, templateName: v.template || null, templateLanguage: alert.templateLanguage || 'en' } }, 'Staff alerts saved');
    }) }, el('h2', {}, 'Staff alerts'),
    el('div', { class: 'row' },
      field('phone', 'Staff WhatsApp number', { type: 'tel', value: alert.phone || '', hint: 'Leave it empty to turn alerts off.' }),
      field('template', 'Approved template name', { value: alert.templateName || '', hint: 'Without one, staff must message the business number every day.' })),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save staff alerts'))),
  ];
}

// ------------------------------------------------------------------- start

function frame(current, ...content) {
  const waiting = clients.reduce((n, c) => n + c.waitingQuestions, 0);
  shell({ icon: ICON, title: 'PageReply', current, onSignOut: signOut,
    nav: [['home', 'Today'], ['leads', 'Leads'], ['clients', 'Clients', waiting]] }, content);
}

function route() {
  if (!key) return showLogin();
  const [page, id, tab] = location.hash.slice(1).split('/');
  const c = page === 'client' && clients.find(x => x.projectId === id);
  document.title = `${c ? c.projectName : { leads: 'Leads', clients: 'Clients' }[page] || 'Today'} · PageReply`;
  if (c) {
    // The chosen tab goes in the address, so saving or uploading stays on it.
    const shown = TABS[tab] ? tab : c.documentCount ? 'waiting' : 'documents';
    history.replaceState(null, '', `#client/${id}/${shown}`);
    return showClient(c, shown);
  }
  if (page === 'clients' || page === 'client') return showClients();
  if (page === 'leads') {
    showLeads();
    const lead = leads.find(l => l.leadId === id);
    if (lead) { history.replaceState(null, '', '#leads'); editLead(lead); }
    return undefined;
  }
  return showHome();
}

window.addEventListener('hashchange', route);
if (key) load().then(route).catch(error => { if (key) bare(el('p', { class: 'error' }, error.message)); else toast(error.message); });
else showLogin();
