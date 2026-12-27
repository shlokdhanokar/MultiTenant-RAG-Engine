// Shared by the owner's CRM and the client portal.
// Everything shown is inserted as text, never as HTML: customers write some of it.

const app = document.getElementById('app');

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (name === 'class') node.className = value;
    else if (name in node && !name.startsWith('aria') && name !== 'list') node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.flat(3).filter(c => c !== null && c !== undefined && c !== false));
  return node;
}

let toastTimer;
export function toast(text) {
  const box = document.getElementById('toast');
  box.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.textContent = ''; }, 5000);
}

// Returns a function that calls the server and throws readable errors.
export function client(base, headers, onSignedOut) {
  return async (path, { method = 'GET', json, form } = {}) => {
    const send = { ...headers() };
    if (json) send['Content-Type'] = 'application/json';
    let response;
    try {
      response = await fetch(base + path, { method, headers: send, body: json ? JSON.stringify(json) : form });
    } catch {
      throw new Error('Could not reach the server. Check your connection and try again.');
    }
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) onSignedOut();
    if (response.status === 429) throw new Error('Too many tries for now. Please wait a while and try again.');
    if (!response.ok) throw new Error(body.error || `The server answered with error ${response.status}.`);
    return body;
  };
}

// Disables the button while work runs and shows any problem.
export function run(work) {
  return async event => {
    event.preventDefault();
    const button = event.submitter || (event.currentTarget.tagName === 'BUTTON' ? event.currentTarget : null);
    if (button) button.disabled = true;
    try { await work(event); } catch (error) { toast(error.message); }
    if (button) button.disabled = false;
  };
}

// ------------------------------------------------------------------- words

export const number = n => n.toLocaleString('en-IN');
export const plural = (n, one, many = one + 's') => `${number(n)} ${n === 1 ? one : many}`;
export const when = iso => new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
export const day = text => new Date(text + 'T00:00').toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
export const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10); };
export const daysUntil = text => Math.round((new Date(text + 'T00:00') - new Date(today() + 'T00:00')) / 864e5);
export const phoneText = p => /^\d+$/.test(p || '') ? '+' + p : (p || 'Unknown number');

// Digits for a wa.me link, or null when there is no usable number.
export function waNumber(phone) {
  const digits = String(phone || '').replace(/\D/g, '');
  if (digits.length === 10) return '91' + digits;
  return digits.length >= 11 && digits.length <= 15 && !/[a-z]/i.test(phone) ? digits : null;
}
export function waLink(phone, label, text) {
  const to = waNumber(phone);
  return to && el('a', { class: 'button', target: '_blank', rel: 'noopener noreferrer',
    href: `https://wa.me/${to}${text ? '?text=' + encodeURIComponent(text) : ''}` }, label);
}

export function status(c) {
  if (c.projectStatus !== 'active') return ['grey', 'Paused'];
  if (c.replyLimit !== null && c.replyLimit !== undefined && c.repliesThisMonth >= c.replyLimit) return ['red', 'Out of replies'];
  if (c.trialEndsAt) {
    const hours = (new Date(c.trialEndsAt) - Date.now()) / 36e5;
    if (hours <= 0) return ['red', 'Trial ended'];
    return ['amber', hours < 24 ? `Trial: ${plural(Math.ceil(hours), 'hour')} left` : `Trial: ${plural(Math.ceil(hours / 24), 'day')} left`];
  }
  if (!c.whatsapp) return ['grey', 'Setting up'];
  return ['green', 'Active'];
}
export const pill = c => { const [colour, text] = status(c); return el('span', { class: `pill ${colour}` }, text); };

export function replies(c) {
  const limit = c.replyLimit;
  if (limit === null || limit === undefined) return el('span', {}, `${plural(c.repliesThisMonth, 'reply', 'replies')} this month`);
  return el('span', {}, `${number(c.repliesThisMonth)} of ${number(limit)} replies`,
    el('progress', { max: Math.max(limit, 1), value: Math.min(c.repliesThisMonth, limit), 'aria-label': 'Replies used this month' }));
}

// ------------------------------------------------------------------- parts

export function field(name, label, { hint, area, ...props } = {}) {
  return el('label', {}, label, hint && el('span', { class: 'hint' }, hint),
    el(area ? 'textarea' : 'input', { name, ...props }));
}
export function choice(name, label, options, value, hint) {
  return el('label', {}, label, hint && el('span', { class: 'hint' }, hint),
    el('select', { name }, options.map(o => { const [v, text] = [o].flat().length > 1 ? o : [o, o]; return el('option', { value: v, selected: v === value }, text); })));
}
export const values = form => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, typeof v === 'string' ? v.trim() : v]));
export const card = (title, ...content) => el('section', { class: 'card' }, title && el('h2', {}, title), content);
export const empty = (title, text, action) => el('div', { class: 'card empty' }, el('h2', {}, title), el('p', { class: 'muted' }, text), action);
export const tile = (label, value, note, go) => el(go ? 'button' : 'div', { class: 'tile', onclick: go },
  el('span', { class: 'muted' }, label), el('strong', {}, value), note && el('span', { class: 'small muted' }, note));

export function openDialog(title, content, submitText, onSubmit) {
  const dialog = el('dialog', { onclose: () => dialog.remove(), 'aria-label': title }, el('form', {
    onsubmit: run(async event => { await onSubmit(values(event.target), dialog); }),
  }, el('h2', {}, title), content,
  el('div', { class: 'actions' }, submitText && el('button', { class: 'primary' }, submitText),
    el('button', { type: 'button', onclick: () => dialog.close() }, submitText ? 'Cancel' : 'Close'))));
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

// Asks for a second press instead of opening a pop-up.
export function deleteButton(work, text = 'Delete') {
  let armed = false;
  const button = el('button', { type: 'button', class: 'danger', onclick: event => {
    if (armed) return run(work)(event);
    armed = true;
    button.textContent = 'Press again to confirm';
    setTimeout(() => { armed = false; button.textContent = text; }, 4000);
  } }, text);
  return button;
}

export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied'); }
  catch { toast('Could not copy. Select the text and copy it yourself.'); }
}

// The page frame: a side menu on a computer, a row of tabs on a phone.
export function shell({ icon, title, nav, current, onSignOut }, ...content) {
  app.replaceChildren(el('div', { class: 'shell' },
    el('header', { class: 'side' },
      el('div', { class: 'brand' }, el('img', { src: icon, alt: '' }), el('strong', {}, title)),
      el('nav', { 'aria-label': 'Main' }, nav.map(([id, text, count]) =>
        el('a', { href: '#' + id, 'aria-current': id === current ? 'page' : null }, text,
          count > 0 && el('span', { class: 'count' }, number(count))))),
      el('button', { class: 'link', onclick: onSignOut }, 'Sign out')),
    el('main', {}, content)));
  // On a phone the menu scrolls sideways, so bring the open page and tab into view.
  for (const here of app.querySelectorAll('nav [aria-current], .tabs [aria-selected="true"]'))
    here.parentNode.scrollLeft = here.offsetLeft - here.parentNode.offsetLeft - 60;
}
export function bare(...content) { app.replaceChildren(el('main', { class: 'bare' }, content)); }
export const heading = (title, note, ...actions) => el('div', { class: 'bar' },
  el('div', {}, el('h1', {}, title), note && el('p', { class: 'muted' }, note)), el('div', { class: 'actions' }, actions));

// ---------------------------------------------- views used by owner and client

export function questionsView(handoffs, close) {
  if (!handoffs.length) return empty('Nothing is waiting', 'Questions the assistant cannot answer appear here.');
  const reasons = { unanswered: 'Not in the documents', error: 'Technical problem', trial_ended: 'Trial had ended', limit_reached: 'Out of replies' };
  const alerts = { sent: 'Staff alerted', failed: 'Staff alert not delivered', not_configured: 'No staff number set' };
  return card(null, handoffs.map(h => el('div', { class: 'item' },
    el('div', {}, el('strong', {}, h.question),
      el('p', { class: 'small muted' }, [h.customerName, phoneText(h.customer), when(h.createdAt)].filter(Boolean).join(' · ')),
      el('p', { class: h.alertStatus === 'sent' ? 'small muted' : 'small error' }, `${reasons[h.reason] || h.reason} · ${alerts[h.alertStatus] || h.alertStatus}`)),
    el('div', { class: 'actions' }, waLink(h.customer, 'Reply on WhatsApp'),
      el('button', { onclick: run(() => close(h)) }, 'Mark handled')))));
}

export function chatsView(chats) {
  if (!chats.length) return empty('No customer chats yet', 'Chats appear here when customers message the business number.');
  return card(null, chats.map(chat => el('details', {},
    el('summary', {}, el('strong', {}, phoneText(chat.customer)), ' ',
      el('span', { class: 'muted small' }, `${when(chat.updatedAt)} · ${chat.messages[chat.messages.length - 1].text.slice(0, 70)}`)),
    el('div', { class: 'messages' }, chat.messages.map(m => el('div', { class: `message ${m.from}` }, m.text))))));
}

export function documentsView(api, base, documents, refresh) {
  const uploader = el('input', { type: 'file', hidden: true, accept: '.pdf,.docx,.pptx,.xlsx,.png,.jpg,.jpeg,.webp,.tiff,.bmp',
    onchange: async () => {
      const file = uploader.files[0];
      if (!file) return;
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
  return [documents.length ? card(null, documents.map(d => el('div', { class: 'item' },
    el('div', {}, el('strong', {}, d.fileName), el('p', { class: 'small muted' }, d.pages ? plural(d.pages, 'page') : 'Uploaded')),
    deleteButton(async () => {
      await api(`${base}/${d.documentId}`, { method: 'DELETE' });
      await refresh(`${d.fileName} is deleted`);
    }))))
    : empty('No documents yet', 'The assistant can only answer from what you upload.'),
  el('div', { class: 'actions' }, button, uploader),
  el('p', { class: 'hint' }, 'PDF, Word, Excel, PowerPoint or a photo, up to 25 MB. A file with the same name replaces the old version.')];
}

export function tryView(api, path, note) {
  const chatId = crypto.getRandomValues(new Uint32Array(3)).join('');
  const list = el('div', { class: 'messages', 'aria-live': 'polite' });
  const input = el('input', { name: 'question', required: true, maxLength: 1000, autocomplete: 'off', 'aria-label': 'Question', placeholder: 'Ask as a customer would, in any language' });
  return card(null, el('p', { class: 'muted' }, note), list, el('form', { class: 'ask', onsubmit: run(async () => {
    const question = input.value.trim();
    if (!question) return;
    input.value = '';
    const waiting = el('div', { class: 'message assistant muted' }, 'Thinking…');
    list.append(el('div', { class: 'message customer' }, question), waiting);
    try {
      const r = await api(path, { method: 'POST', json: { question, chatId } });
      waiting.replaceWith(el('div', { class: 'message assistant' }, r.answer,
        !r.answered && el('span', { class: 'note' }, 'Not in the documents. For a real customer, staff would be alerted.')));
    } catch (error) { waiting.previousSibling.remove(); waiting.remove(); input.value = question; throw error; }
    input.focus();
  }) }, input, el('button', { class: 'primary' }, 'Ask')));
}

// Shows "Loading…" and then the content, or the problem.
export async function fill(box, work) {
  box.replaceChildren(el('p', { class: 'muted' }, 'Loading…'));
  try { box.replaceChildren(...[await work()].flat().filter(Boolean)); }
  catch (error) { box.replaceChildren(el('p', { class: 'error' }, error.message)); }
}
