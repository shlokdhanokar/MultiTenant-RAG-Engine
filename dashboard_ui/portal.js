// The page a business signs in to. It can only ever reach its own data: the
// server works out the business from the sign-in, not from anything sent here.
import { bare, card, chatsView, client, day, daysUntil, documentsView, el, field, fill, heading, number, phoneText,
  pill, plural, questionsView, run, shell, tile, toast, tryView } from './common.js';

const ICON = '/portal/icon.png';
const PAGES = { home: 'Home', questions: 'Questions', chats: 'Chats', documents: 'Documents', try: 'Try it', settings: 'Settings' };
let me = null;
const api = client('/portal/api', () => ({ 'X-Requested-With': 'pagereply' }), () => { if (me) { me = null; showLogin(); } });

const loadMe = async () => { me = await api('/me'); };
const go = page => () => { location.hash = page; };

// ----------------------------------------------------------------- sign in

const front = (title, text, form) => bare(el('div', { class: 'card login' },
  el('img', { src: ICON, alt: '' }), el('h1', {}, title), el('p', { class: 'muted' }, text), form));

function showLogin() {
  document.title = 'Sign in · PageReply';
  front('Sign in to PageReply', 'See your customers’ questions and keep your assistant up to date.', el('form', {
    onsubmit: run(async event => {
      const form = new FormData(event.target);
      await api('/login', { method: 'POST', json: { phone: form.get('phone'), password: form.get('password') } });
      await loadMe();
      toast('');
      route();
    }),
  },
  field('phone', 'Phone number', { type: 'tel', required: true, autocomplete: 'username', placeholder: '98765 43210' }),
  field('password', 'Password', { type: 'password', required: true, autocomplete: 'current-password' }),
  el('div', { class: 'actions' }, el('button', { class: 'primary wide' }, 'Sign in')),
  el('p', { class: 'hint' }, 'Forgot your password? Ask PageReply for a new link.')));
}

function showSetup(token) {
  document.title = 'Choose a password · PageReply';
  front('Welcome to PageReply', 'Choose a password. Next time, sign in with your phone number and this password.', el('form', {
    onsubmit: run(async event => {
      const form = new FormData(event.target);
      if (form.get('password') !== form.get('again')) throw new Error('The two passwords are not the same');
      await api('/setup', { method: 'POST', json: { token, password: form.get('password') } });
      // The link is used up, so take it out of the address and the history.
      history.replaceState(null, '', location.pathname);
      await loadMe();
      toast('');
      route();
    }),
  },
  field('password', 'New password', { type: 'password', required: true, minLength: 8, maxLength: 128, autocomplete: 'new-password', hint: 'At least 8 characters.' }),
  field('again', 'Type it again', { type: 'password', required: true, autocomplete: 'new-password' }),
  el('div', { class: 'actions' }, el('button', { class: 'primary wide' }, 'Save and open'))));
}

const signOut = run(async () => { me = null; await api('/logout', { method: 'POST' }).catch(() => {}); history.replaceState(null, '', location.pathname); showLogin(); });

// ------------------------------------------------------------------- pages

function home(b) {
  const steps = [[b.documentCount > 0, 'Upload your price list or service details', 'documents'],
    [Boolean(b.staffPhone), 'Add the staff number that gets alerts', 'settings'],
    [b.whatsapp, 'PageReply connects your WhatsApp number', null]];
  const used = b.replyLimit === null ? 'No monthly limit' : `of ${number(b.replyLimit)} this month`;
  const due = b.nextPaymentDue && !b.trialEndsAt;
  return [
    heading(b.projectName, null, pill(b)),
    steps.some(([done]) => !done) && card('Before your assistant goes live', el('ul', { class: 'steps' }, steps.map(([done, text, page]) =>
      el('li', { class: done ? 'done' : '' }, page && !done ? el('a', { href: '#' + page }, text) : text)))),
    el('div', { class: 'tiles' },
      tile('Waiting for you', number(b.waitingQuestions), b.waitingQuestions ? 'Customers need a person' : 'Nothing to answer', go('questions')),
      tile('Replies sent', number(b.repliesThisMonth), used),
      tile('Documents', number(b.documentCount), 'What the assistant knows', go('documents')),
      due && tile('Next payment', day(b.nextPaymentDue), daysUntil(b.nextPaymentDue) < 0 ? 'Overdue' : 'To PageReply')),
    b.projectStatus !== 'active' && card('Replies are paused', el('p', { class: 'muted' }, 'Your assistant is not answering customers now. Contact PageReply to start it again.')),
    card('How it works', el('p', { class: 'muted' }, 'The assistant answers only from your documents. When it does not know, it tells the customer that your staff will reply, and the question waits under Questions.')),
  ];
}

const refresh = async message => { await loadMe(); toast(message); route(); };

function settings(b) {
  return [
    el('form', { class: 'card', onsubmit: run(async event => {
      await api('/staff', { method: 'POST', json: { phone: new FormData(event.target).get('phone') } });
      await refresh('Staff number saved');
    }) }, el('h2', {}, 'Staff alerts'),
    field('phone', 'Staff WhatsApp number', { type: 'tel', value: b.staffPhone || '', placeholder: '98765 43210', hint: 'This person gets a WhatsApp message when a customer needs a reply. Leave it empty to turn alerts off.' }),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Save number'))),
    el('form', { class: 'card', onsubmit: run(async event => {
      const form = event.target, v = new FormData(form);
      await api('/password', { method: 'POST', json: { old: v.get('old'), new: v.get('new') } });
      form.reset();
      toast('Password changed. Other devices are signed out.');
    }) }, el('h2', {}, 'Password'), el('p', { class: 'muted' }, `You sign in with ${phoneText(me.phone)}.`),
    el('div', { class: 'row' },
      field('old', 'Current password', { type: 'password', required: true, autocomplete: 'current-password' }),
      field('new', 'New password', { type: 'password', required: true, minLength: 8, maxLength: 128, autocomplete: 'new-password' })),
    el('div', { class: 'actions' }, el('button', { class: 'primary' }, 'Change password'))),
  ];
}

async function route() {
  if (!me) return;
  const b = me.business;
  const page = PAGES[location.hash.slice(1)] ? location.hash.slice(1) : 'home';
  document.title = `${PAGES[page]} · ${b.projectName}`;
  const frame = { icon: ICON, title: 'PageReply', current: page, onSignOut: signOut,
    nav: Object.entries(PAGES).map(([id, text]) => [id, text, id === 'questions' ? b.waitingQuestions : 0]) };
  if (page === 'home') return shell(frame, home(b));

  const box = el('div');
  const notes = {
    questions: b.waitingQuestions ? `${plural(b.waitingQuestions, 'customer is', 'customers are')} waiting for a person` : null,
    chats: 'The 50 most recent customers',
    documents: 'Your assistant answers only from these',
  };
  shell(frame, heading(PAGES[page], notes[page]), box);
  fill(box, {
    questions: async () => questionsView((await api('/questions')).handoffs, async h => {
      await api(`/questions/${h.handoffId}/close`, { method: 'POST' });
      await refresh('Marked as handled');
    }),
    chats: async () => chatsView((await api('/chats')).chats),
    documents: async () => documentsView(api, '/documents', (await api('/documents')).documents, refresh),
    try: async () => tryView(api, '/ask', 'Test your assistant here. Tests don’t use your monthly replies or alert staff. You can ask 10 a day.'),
    settings: async () => settings(b),
  }[page]);
}

window.addEventListener('hashchange', () => { if (location.hash.startsWith('#setup=')) location.reload(); else route(); });
const link = location.hash.match(/^#setup=([\w-]+)$/);
if (link) showSetup(link[1]);
else loadMe().then(route, showLogin);
// Bring new questions in when the person comes back to the page.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && me && ['', '#home', '#questions'].includes(location.hash)) loadMe().then(route, () => {});
});
