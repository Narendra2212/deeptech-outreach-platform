/* Banking: statements read in, and what each line was.
   Reads what the bank says. It has no way to pay, and asks for no password. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, facts, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';

const B = '/api/banking';
const nav = (tab) => html`<h1>Banking</h1>${subtabs('banking', ['lines', 'accounts', 'rules'], tab)}`;
const MEANINGS = [
  ['bank_charge', 'Bank charge'], ['interest', 'Interest'], ['transfer', 'Transfer between own accounts'], ['tax', 'Tax or duty'], ['salary', 'Salary'],
  ['refund', 'Refund'], ['card', 'Card payment'], ['owner', 'From or to an owner'], ['other', 'Something else'],
];
const meaning = (key) => Object.fromEntries(MEANINGS)[key] ?? words(key);
const amount = (v, currency) => (v.startsWith('-') ? html`−${money(v.slice(1), currency)}` : html`<strong>+${money(v, currency)}</strong>`);

export async function renderBanking(host, [tab = 'lines', state = 'open'] = []) {
  if (tab === 'accounts') await renderAccounts(host);
  else if (tab === 'rules') await renderRules(host);
  else await renderLines(host, state);
}

/** Show what a file holds, then add it. */
function readStatement(account) {
  ask(`Read a statement of ${account.name}`, [
    { name: 'file', label: 'CSV or Excel file from net banking', type: 'file', required: true, hint: 'Download it yourself. Lines that are here already are not added twice.' },
  ], async ({ file }) => {
    const path = `${B}/accounts/${account.id}/statements`;
    const seen = await api.upload(path, file, { filename: file.name, keep: false });
    const cash = (v) => money(v, account.currency);
    ask('Is this right?', [{
      name: 'agree', type: 'checkbox', required: true, label: `Add ${seen.added} lines, from ${seen.first_on} to ${seen.last_on}`,
      hint: `${seen.known} are here already. Money in ${cash(seen.money_in)}, money out ${cash(seen.money_out)}${seen.balance ? `, balance at the end ${cash(seen.balance)}` : ''}. ${seen.problem ?? 'The running balance adds up.'}`,
    }], async ({ agree }) => {
      if (!agree) throw new Error('Tick the box to add the lines');
      const done = await api.upload(path, file, { filename: file.name, keep: true });
      toast(`${done.added} added, ${done.matched ?? 0} matched, ${done.open ?? 0} to explain`);
      reload();
    }, 'Add them');
  }, 'Read it');
}

async function renderLines(host, state) {
  const [{ items, total }, accounts] = await Promise.all([api.get(`${B}/lines`, state === 'all' ? {} : { state }), api.get(`${B}/accounts`)]);
  const writer = can('finance.write');
  const post = async (id, path, body) => { await api.post(`${B}/lines/${id}/${path}`, body); reload(); };
  const what = (l) => {
    if (l.state === 'matched') return html`${pill('matched')} ${words(l.record_kind)}`;
    if (l.state === 'explained') return html`${meaning(l.meaning)}<div class="muted">${l.note}</div>`;
    return html`${l.suggestions.map((s) => html`<div>${s.likely ? pill('likely') : ''} <a href="${s.link}">${s.label}</a>
      ${writer ? button('match', s.recorded ? 'It is this' : 'Record it and match', { id: l.id, kind: s.kind, key: s.id }) : ''}</div>`)}
      ${l.suggestions.length ? '' : html`<span class="muted">Nothing recorded fits.</span>`}`;
  };
  show(host, html`${nav('lines')}
    <p class="muted">Lines are tied to payments and receipts by amount and reference. What is not certain waits here for a person.</p>
    ${accounts.items.length ? '' : html`<div class="banner info">Add the company's bank account first, under accounts. Then read its statement.</div>`}
    ${panel(`${state === 'open' ? 'To explain' : state === 'all' ? 'All lines' : words(state)} (${total})`, table([
      ['Date', (l) => html`${l.on}<div class="muted">${l.account}</div>`], ['At the bank', (l) => html`${l.description}<div class="muted">${l.reference}</div>`],
      ['Amount', (l) => amount(l.amount, l.currency), 'num'], ['What it was', what],
      ['', (l) => writer && (l.state === 'open' ? button('explain', 'Say what it was', { id: l.id, text: l.description, out: l.amount.startsWith('-') }) : button('reopen', 'Open again', { id: l.id }))],
    ], items, state === 'open' ? 'Every line is explained.' : 'No lines.'), html`<div class="inline-actions">
      ${['open', 'matched', 'explained', 'all'].map((s) => (s === state ? '' : html`<a href="#/banking/lines/${s}">${s === 'open' ? 'To explain' : words(s)}</a>`))}
      ${writer ? accounts.items.filter((a) => a.is_active && !a.is_fed).map((a) => button('read', `Read ${a.name}`, { id: a.id }, 'small primary')) : ''}</div>`)}`, {
    read: ({ id }) => readStatement(accounts.items.find((a) => a.id === id)),
    match: ({ id, kind, key }) => post(id, 'match', { kind, id: key }),
    explain: ({ id, text, out }) => ask('What was it?', [
      { name: 'meaning', label: 'It was', required: true, options: MEANINGS }, { name: 'note', label: 'Note' },
      { name: 'contains', label: 'Do the same for every line that contains', hint: `Leave empty for this line only. The bank wrote: ${text}` },
    ], async ({ contains, ...said }) => {
      await api.post(`${B}/lines/${id}/explain`, said);
      if (contains) await api.post(`${B}/rules`, { ...said, contains, direction: out ? 'out' : 'in' });
      reload();
    }),
    reopen: ({ id }) => ask('Open this line again', [{ name: 'reason', label: 'Why', required: true, hint: 'A payment recorded with it stays recorded.' }], (v) => post(id, 'reopen', v), 'Open'),
  });
}

const accountFields = (a = {}) => [
  { name: 'name', label: 'Name', required: true, value: a.name, hint: 'Such as Current account.' }, { name: 'bank', label: 'Bank', required: true, value: a.bank },
  { name: 'last_digits', label: 'Last four digits', required: true, value: a.last_digits, hint: 'Never enter the full number, a password, a PIN or an OTP.' },
  ...(a.id ? [] : [{ name: 'currency', label: 'Currency', required: true, value: 'INR' }]),
  { name: 'is_fed', label: 'Read new lines through the connected bank service', type: 'checkbox', value: a.is_fed },
  { name: 'records_payments', label: 'Record an approved bill as paid when one line certainly pays it', type: 'checkbox', value: a.records_payments },
  ...(a.id ? [{ name: 'is_active', label: 'In use', type: 'checkbox', value: a.is_active }] : []),
];

async function renderAccounts(host) {
  const { items, feed_connected: connected } = await api.get(`${B}/accounts`);
  const reads = await Promise.all(items.map((a) => api.get(`${B}/accounts/${a.id}/statements`)));
  const writer = can('finance.write');
  show(host, html`${nav('accounts')}
    <div class="banner info">${connected ? 'A bank service is connected. It can only read.' : html`No bank service is connected. Statements are read from files. To connect RazorpayX, add its key under <a href="#/settings">Settings</a>.`}</div>
    ${items.map((a, i) => panel(html`${a.name} ${a.is_active ? '' : pill('not in use')} ${a.is_fed ? pill('fed') : ''}`, html`${facts([
      ['Bank', `${a.bank}, ending ${a.last_digits}`], ['Balance', a.balance && money(a.balance, a.currency)], ['Known up to', a.covered_to], ['Lines to explain', String(a.open_lines)],
      ['Last read from the bank', a.fed_at && dateTime(a.fed_at)], ['Records bills as paid', a.records_payments ? 'When there is no doubt' : 'Only when a person says so'],
    ])}${table([
      ['Read', (r) => dateTime(r.imported_at)], ['From', (r) => (r.source === 'feed' ? 'the bank service' : r.source)], ['Days', (r) => `${r.first_on} to ${r.last_on}`],
      ['Added', (r) => String(r.added), 'num'], ['Check', (r) => r.problem ?? 'Balance adds up'],
    ], reads[i].items.slice(0, 5), 'No statement read yet.')}`, writer ? html`<div class="inline-actions">${a.is_active && !a.is_fed ? button('read', 'Read a statement', { id: a.id }, 'small primary') : ''}${button('edit', 'Edit', { id: a.id })}</div>` : ''))}
    ${items.length ? '' : html`<p class="empty">No bank accounts yet.</p>`}
    ${writer ? button('add', 'Add an account', {}, 'primary') : ''}`, {
    add: () => ask('Add an account', accountFields(), async (v) => { await api.post(`${B}/accounts`, v); reload(); }),
    edit: ({ id }) => ask('Edit account', accountFields(items.find((a) => a.id === id)), async (v) => { await api.patch(`${B}/accounts/${id}`, v); reload(); }),
    read: ({ id }) => readStatement(items.find((a) => a.id === id)),
  });
}

async function renderRules(host) {
  const { items } = await api.get(`${B}/rules`);
  const writer = can('finance.write');
  show(host, html`${nav('rules')}<p class="muted">Lines that always mean the same, such as bank charges. Payments of bills are matched first.</p>
    ${panel('Rules', table([
      ['When the line contains', (r) => r.contains], ['Money', (r) => ({ in: 'in', out: 'out' }[r.direction] ?? 'both')], ['It is', (r) => html`${meaning(r.meaning)}<div class="muted">${r.note}</div>`],
      ['Added by', (r) => r.created_by], ['', (r) => writer && button('switch', r.is_active ? 'Switch off' : 'Switch on', { id: r.id, on: !r.is_active })],
    ], items, 'No rules yet.'), writer ? button('add', 'Add a rule', {}, 'primary') : '')}`, {
    add: () => ask('Add a rule', [
      { name: 'contains', label: 'When the line contains', required: true }, { name: 'direction', label: 'Money', options: [['in', 'in'], ['out', 'out']] },
      { name: 'meaning', label: 'It is', required: true, options: MEANINGS }, { name: 'note', label: 'Note' },
    ], async (v) => { const made = await api.post(`${B}/rules`, v); toast(`${made.explained} open lines explained`); reload(); }),
    switch: async ({ id, on }) => { await api.patch(`${B}/rules/${id}`, { is_active: on }); reload(); },
  });
}
