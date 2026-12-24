/* Spending: budgets, purchases, bills, cash and runway.
   Management figures. The official accounts stay with the accountant or in ERPNext. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, pill, reload, show, subtabs, table } from '../ui.js';
import { said } from './projects.js';

const S = '/api/spending';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const nav = (tab) => html`<h1>Spending</h1>${subtabs('spending', ['budgets', 'purchases', 'bills', ...(can('finance.read') ? ['cash'] : [])], tab)}`;

export async function renderSpending(host, [tab = 'budgets', id] = []) {
  if (tab === 'budgets' && Number(id)) await renderBudget(host, id);
  else if (tab === 'purchases' && Number(id)) await renderPurchase(host, id);
  else if (tab === 'bills' && Number(id)) await renderBill(host, id);
  else if (tab === 'purchases') await renderPurchases(host);
  else if (tab === 'bills') await renderBills(host);
  else if (tab === 'cash' && can('finance.read')) await renderCash(host);
  else await renderBudgets(host);
}

const reasonField = [{ name: 'reason', label: 'Reason', type: 'textarea', required: true }];
/** Read "Motors 250000" on each line. */
const readAmounts = (text) => text.split('\n').filter((l) => l.trim()).map((line) => {
  const match = /^(.*\S)\s+([\d,.]+)\s*$/.exec(line);
  if (!match) throw new Error(`"${line.trim()}" needs a name and an amount`);
  return { category: match[1], amount: match[2].replaceAll(',', '') };
});
const amountsField = (value) => ({
  name: 'lines', label: 'One line for each category: name, then the amount', type: 'textarea', required: true, value, hint: 'For example: Motors and controllers 250000',
});

/* -- budgets ---------------------------------------------------------------------- */

const lineTable = (lines) => table([
  ['Category', (l) => l.category], ['Planned', (l) => money(l.planned), 'num'], ['On order', (l) => money(l.committed), 'num'],
  ['Billed', (l) => money(l.billed), 'num'], ['Paid', (l) => money(l.paid), 'num'],
  ['Left', (l) => html`${money(l.left)}${l.over ? html` ${pill('over budget')}` : ''}`, 'num'],
], lines, 'Nothing agreed yet.');

const totals = (b) => facts([
  ['Planned', money(b.totals.planned, b.currency)], ['Spent and on order', money(add(b.totals.billed, b.totals.committed), b.currency)], ['Left', money(b.totals.left, b.currency)],
]);
/** Sum two decimal strings exactly, in hundredths. */
const add = (...values) => {
  const cents = values.reduce((sum, v) => {
    const [whole, part = ''] = v.replace('-', '').split('.');
    const n = BigInt(whole + part.padEnd(2, '0').slice(0, 2));
    return v.startsWith('-') ? sum - n : sum + n;
  }, 0n);
  const text = String(cents < 0n ? -cents : cents).padStart(3, '0');
  return `${cents < 0n ? '-' : ''}${text.slice(0, -2)}.${text.slice(-2)}`;
};

async function renderBudgets(host) {
  const [{ budgets, grants }, choices] = await Promise.all([api.get(`${S}/budgets`), api.get(`${S}/choices`)]);
  const writer = can('spending.write');
  show(host, html`${nav('budgets')}
    <p class="muted">Planned against actual. “On order” is agreed and not billed yet, so nothing is counted twice.</p>
    ${budgets.map((b) => panel(html`<a href="#/spending/budgets/${String(b.id)}">${b.name}</a> ${pill(b.state)} ${b.confidential ? pill('confidential') : ''}`,
      html`${b.project_name ? html`<p class="muted">For ${b.project_name}</p>` : ''}${totals(b)}${lineTable(b.lines)}${b.proposal ? html`<p class="muted">New amounts are waiting. Open the budget to see them.</p>` : ''}`))}
    ${budgets.length ? '' : html`<p class="empty">No budgets yet.</p>`}
    ${writer ? html`<div class="inline-actions">${button('add', 'New budget', {}, 'primary')}</div>` : ''}
    <h2>Grants</h2>
    ${grants.map((g) => panel(html`<a href="#/grants/applications/${String(g.id)}">${g.name}</a>`, html`<p class="muted">${g.funder}. The budget agreed with the funder.</p>${totals(g)}${lineTable(g.lines)}`))}
    ${grants.length ? '' : html`<p class="empty">No awarded grant. A grant's budget appears here once it is awarded.</p>`}`, {
    add: () => ask('New budget', [
      { name: 'name', label: 'Name', required: true }, { name: 'project_id', label: 'Project', whole: true, options: choices.projects.map((p) => [p.id, p.name]), hint: 'Leave empty for the cost of running the company.' },
      { name: 'starts_on', label: 'From', type: 'date' }, { name: 'ends_on', label: 'Until', type: 'date' }, amountsField(),
      { name: 'reason', label: 'What it is based on', type: 'textarea' },
      ...(can('finance.write') ? [{ name: 'confidential', label: 'Confidential, for finance only (such as salaries)', type: 'checkbox' }] : []),
    ], async (v) => {
      const made = await api.post(`${S}/budgets`, { ...v, lines: readAmounts(v.lines) });
      toast('Sent for approval');
      window.location.hash = `#/spending/budgets/${made.id}`;
    }, 'Ask for approval'),
  });
}

async function renderBudget(host, id) {
  const url = `${S}/budgets/${id}`;
  const b = await api.get(url);
  const writer = can('spending.write') && b.state !== 'closed';
  const approved = b.approval?.state === 'approved';
  const send = async (method, path, body, done) => { await api[method](`${url}${path}`, body); if (done) toast(done); reload(); };
  const current = b.proposal ?? b.lines.map((l) => [l.category, l.planned]);
  show(host, html`${nav('budgets')}
    ${panel(html`${b.name} ${pill(b.state)} ${b.confidential ? pill('confidential') : ''}`, html`${facts([
      ['Project', b.project_id && html`<a href="#/projects/${String(b.project_id)}">${b.project_name}</a>`], ['From', b.starts_on], ['Until', b.ends_on], ['Note', b.note],
    ])}${b.lines.length ? totals(b) : ''}${lineTable(b.lines)}`, writer ? html`<div class="inline-actions">${button('edit', 'Edit')}${button('propose', 'Change amounts')}
      ${b.state === 'active' ? button('close', 'Close') : ''}</div>` : '')}
    ${b.proposal ? panel('Waiting to be agreed', html`${b.proposal_reason ? html`<p>${b.proposal_reason}</p>` : ''}${table([
      ['Category', (l) => l[0]], ['New amount', (l) => money(l[1], b.currency), 'num'],
      ['Now', (l) => money(b.lines.find((x) => x.category.toLowerCase() === l[0].toLowerCase())?.planned), 'num'],
    ], b.proposal)}${said(b.approval)}${approved || b.approval?.state === 'rejected' ? '' : html`<p class="muted">Someone who may approve spending decides. Until then the amounts above hold.</p>`}`,
    writer ? html`<div class="inline-actions">${approved ? button('apply', 'Put into force', {}, 'small primary') : ''}${button('drop', 'Drop it')}</div>` : '') : ''}`, {
    edit: () => ask('Edit budget', [
      { name: 'name', label: 'Name', required: true, value: b.name }, { name: 'starts_on', label: 'From', type: 'date', value: b.starts_on, clear: true },
      { name: 'ends_on', label: 'Until', type: 'date', value: b.ends_on, clear: true }, { name: 'note', label: 'Note', type: 'textarea', value: b.note, clear: true },
      ...(can('finance.write') ? [{ name: 'confidential', label: 'Confidential, for finance only', type: 'checkbox', value: b.confidential }] : []),
    ], (v) => send('patch', '', v)),
    propose: () => ask('Change amounts', [
      amountsField(current.map(([name, amount]) => `${name} ${amount}`).join('\n')),
      { name: 'reason', label: 'Why', type: 'textarea', required: b.state === 'active' },
    ], (v) => send('post', '/proposal', { ...v, lines: readAmounts(v.lines) }, 'Sent for approval'), 'Ask for approval'),
    apply: () => send('post', '/proposal/apply', undefined, 'The new amounts are in force'),
    drop: () => send('del', '/proposal'),
    close: () => ask('Close this budget', reasonField, (v) => send('post', '/close', v)),
  });
}

/* -- what something is charged to ---------------------------------------------------- */

const chargeFields = (c, v = {}) => [
  { name: 'budget_line_id', label: 'Budget', whole: true, value: v.budget_line_id, clear: true, options: c.budget_lines.map((l) => [l.id, l.name]), hint: 'Only budgets in force are listed.' },
  { name: 'grant_line_id', label: 'Grant', whole: true, value: v.grant_line_id, clear: true, options: c.grant_lines.map((l) => [l.id, l.name]), hint: 'Charged to the grant once the bill is fully paid.' },
  { name: 'milestone_id', label: 'Milestone', whole: true, value: v.milestone_id, clear: true, options: c.milestones.map((m) => [m.id, m.name]) },
];
const chargedTo = (c) => [
  ['Budget', c.budget && html`<a href="#/spending/budgets/${String(c.budget.id)}">${c.budget.name}</a>`],
  ['Grant', c.grant && html`<a href="#/grants/applications/${String(c.grant.id)}">${c.grant.name}</a>`],
  ['Milestone', c.milestone && html`<a href="#/projects/milestones/${String(c.milestone.id)}">${c.milestone.name}</a>`],
];

/* -- purchases ------------------------------------------------------------------------- */

/** Read "Motor | 4 | 12500" on each line. */
const readItems = (text) => text.split('\n').filter((l) => l.trim()).map((line) => {
  const [description, quantity, price] = line.split('|').map((x) => x.trim());
  if (!description || !quantity || !price) throw new Error(`"${line.trim()}" needs a description, a quantity and a price`);
  return { description, quantity: quantity.replaceAll(',', ''), unit_price: price.replaceAll(',', '') };
});
const purchaseFields = (c, v = {}) => [
  { name: 'title', label: 'What is needed', required: true, value: v.title }, { name: 'reason', label: 'Why', type: 'textarea', required: true, value: v.reason },
  { name: 'vendor', label: 'Vendor', required: true, value: v.vendor },
  { name: 'lines', label: 'One line for each item: description | quantity | price of one', type: 'textarea', required: true,
    value: v.lines?.map((l) => `${l.description} | ${l.quantity.replace(/\.?0+$/, '')} | ${l.unit_price}`).join('\n'), hint: 'For example: Motor 5 kW | 4 | 12500' },
  { name: 'extra_charges', label: 'Tax, delivery and duty', value: v.extra_charges ?? '0', required: true },
  { name: 'currency', label: 'Currency', required: true, value: v.currency ?? 'INR', hint: 'As the budget or grant is kept. Convert a foreign price and say so under quotes.' },
  { name: 'quotes', label: 'Quotes compared, and where they are', type: 'textarea', value: v.quotes, clear: true },
  { name: 'needed_by', label: 'Needed by', type: 'date', value: v.needed_by, clear: true }, ...chargeFields(c, v),
];

async function renderPurchases(host) {
  const [{ items, total }, choices] = await Promise.all([api.get(`${S}/purchases`), api.get(`${S}/choices`)]);
  show(host, html`${nav('purchases')}
    <p class="muted">Ask, get approval, then order it yourself and record that here. The platform never places an order.</p>
    ${panel(`Purchases (${total})`, table([
      ['Purchase', (p) => html`<a href="#/spending/purchases/${String(p.id)}">${p.title}</a><div class="muted">${p.vendor}</div>`], ['State', (p) => pill(p.state)],
      ['Total', (p) => money(p.total, p.currency), 'num'], ['To be billed', (p) => (Number(p.to_be_billed) ? money(p.to_be_billed) : ''), 'num'],
      ['Needed by', (p) => p.needed_by], ['Asked for by', (p) => p.requested_by],
    ], items, 'No purchases yet.'), can('spending.write') ? button('add', 'New purchase request', {}, 'primary') : '')}`, {
    add: () => ask('New purchase request', purchaseFields(choices), async (v) => {
      const made = await api.post(`${S}/purchases`, { ...v, lines: readItems(v.lines) });
      window.location.hash = `#/spending/purchases/${made.id}`;
    }, 'Save draft'),
  });
}

async function renderPurchase(host, id) {
  const url = `${S}/purchases/${id}`;
  const [p, choices] = await Promise.all([api.get(url), api.get(`${S}/choices`)]);
  const writer = can('spending.write');
  const cash = (v) => money(v, p.currency);
  const draft = writer && p.state === 'draft';
  const asked = writer && p.state === 'pending_approval';
  const approved = p.approval?.state === 'approved';
  const live = writer && ['ordered', 'received'].includes(p.state);
  const send = async (path, body, done) => { await api.post(`${url}${path}`, body); if (done) toast(done); reload(); };
  show(host, html`${nav('purchases')}
    ${panel(html`${p.title} ${pill(p.state)}`, html`${facts([
      ['Vendor', p.vendor], ['Why', p.reason], ['Total', cash(p.total)], ['Needed by', p.needed_by], ...chargedTo(p.charged_to), ['Quotes', p.quotes], ['Asked for by', p.requested_by],
      ['Ordered', p.ordered_on && `${p.ordered_on} by ${p.ordered_by}, reference ${p.order_reference}`], ['Received', p.received_on && `${p.received_on}: ${p.received_note}`],
      ['Billed so far', p.ordered_on && cash(p.billed)], ['Closed because', p.closed_reason],
    ])}${said(p.approval)}${asked && !approved && p.approval?.state !== 'rejected' ? html`<p class="muted">Waiting for someone who may approve spending.</p>` : ''}
    ${asked && approved ? html`<p>Approved. Place the order with the vendor, then record it here.</p>` : ''}`, html`<div class="inline-actions">
      ${draft ? html`${button('edit', 'Edit')}${button('approval', 'Request approval', {}, 'small primary')}` : ''}
      ${asked ? html`${approved ? button('ordered', 'I ordered it', {}, 'small primary') : ''}${button('back', 'Take it back')}` : ''}
      ${writer && p.state === 'ordered' ? button('received', 'It arrived') : ''}${live ? button('bill', 'Record its bill', {}, 'small primary') : ''}
      ${draft || asked || live ? button('end', Number(p.billed) ? 'Nothing more will be billed' : 'Cancel it') : ''}</div>`)}
    ${panel('Items', html`${table([
      ['Item', (l) => l.description], ['Quantity', (l) => l.quantity.replace(/\.?0+$/, ''), 'num'], ['Price of one', (l) => money(l.unit_price), 'num'], ['Total', (l) => money(l.total), 'num'],
    ], p.lines)}${facts([['Tax, delivery and duty', cash(p.extra_charges)], ['Total', cash(p.total)]])}`)}
    ${p.bills.length ? panel('Bills', table([
      ['Bill', (b) => html`<a href="#/spending/bills/${String(b.id)}">${b.number}</a>`], ['Date', (b) => b.billed_on], ['State', (b) => pill(b.state)], ['Amount', (b) => cash(b.amount), 'num'],
    ], p.bills)) : ''}`, {
    edit: () => ask('Edit purchase', purchaseFields(choices, p), async (v) => { await api.patch(url, { ...v, lines: readItems(v.lines) }); reload(); }),
    approval: () => send('/request-approval', undefined, 'Sent for approval'),
    back: () => send('/take-back'),
    ordered: () => ask('Record the order', [
      { name: 'ordered_on', label: 'Ordered on', type: 'date', required: true, value: today() }, { name: 'reference', label: 'Order number or email', required: true },
    ], (v) => send('/ordered', v)),
    received: () => ask('It arrived', [
      { name: 'received_on', label: 'Received on', type: 'date', required: true, value: today() }, { name: 'note', label: 'What arrived, and its condition', type: 'textarea', required: true },
    ], (v) => send('/received', v)),
    bill: () => addBill(choices, { vendor: p.vendor, purchase_id: p.id, currency: p.currency }),
    end: () => ask('End this purchase', reasonField, (v) => send('/end', v), 'End it'),
  });
}

/* -- bills ------------------------------------------------------------------------------- */

const billFields = (c, v = {}, own = true) => [
  { name: 'vendor', label: 'Vendor', required: true, value: v.vendor },
  { name: 'number', label: 'Bill number', required: true, value: v.number, hint: 'If a receipt has none, use its date and amount.' },
  { name: 'billed_on', label: 'Date on the bill', type: 'date', required: true, value: v.billed_on ?? today() }, { name: 'due_on', label: 'To be paid by', type: 'date', value: v.due_on, clear: true },
  { name: 'amount', label: 'Whole amount, tax included', required: true, value: v.amount }, { name: 'tax', label: 'Of which tax', value: v.tax, clear: true, hint: 'As printed on the bill.' },
  { name: 'currency', label: 'Currency', required: true, value: v.currency ?? 'INR' }, { name: 'note', label: 'Note', type: 'textarea', value: v.note, clear: true },
  ...(own ? [
    ...chargeFields(c, v),
    ...(c.monthly_costs.length ? [{ name: 'recurring_id', label: 'Monthly cost', whole: true, value: v.recurring_id, clear: true, options: c.monthly_costs.map((m) => [m.id, m.name]) }] : []),
  ] : []),
];

/** What the reader found, beside where it found it, so a person can compare. */
function readBill(choices, v = {}) {
  ask('Read a bill from its PDF', [{ name: 'file', label: 'The bill as PDF, up to 15 MB', type: 'file', required: true, hint: 'Nothing is saved until you have checked the form that follows. A scan without text cannot be read.' }], async ({ file }) => {
    const { found, like_last_time: before, vendor_as_before: vendor } = await api.upload(`${S}/bills/read`, file);
    const values = Object.fromEntries(Object.entries(found).map(([k, f]) => [k, f.value]));
    // The dialog that is open closes first.
    setTimeout(() => addBill(choices, { ...(v.purchase_id ? {} : before), ...values, ...(vendor && { vendor }), ...v }, file, found));
  }, 'Read');
}

const checkHint = (f, found) => (found[f.name] ? { ...f, hint: `Read from: “${found[f.name].from}”. Check it.` } : f);

function addBill(choices, v = {}, scan = null, found = {}) {
  ask('Record a bill or receipt', [
    ...(v.purchase_id ? [] : [{ name: 'purchase_id', label: 'For a purchase', whole: true, options: choices.purchases.map((p) => [p.id, `${p.name} (${p.total})`]), hint: 'Then what it is spent on comes from the purchase.' }]),
    ...billFields(choices, v, !v.purchase_id).map((f) => checkHint(f, found)),
    ...(scan ? [] : [{ name: 'file', label: 'The bill, up to 15 MB', type: 'file', hint: 'Needed before it can be paid.' }]),
  ], async ({ file = scan, ...given }) => {
    const made = await api.post(`${S}/bills`, { ...(v.purchase_id && { purchase_id: v.purchase_id }), ...given });
    window.location.hash = `#/spending/bills/${made.id}`;
    // The bill is kept even if its file is refused; the message then says why.
    if (file) await api.upload(`${S}/bills/${made.id}/files`, file, { filename: file.name }).then(reload, (error) => toast(error.message, 'bad'));
  }, 'Record');
}

async function renderBills(host) {
  const [owed, all, choices] = await Promise.all([api.get(`${S}/bills`, { unpaid: true }), api.get(`${S}/bills`), api.get(`${S}/choices`)]);
  const columns = [
    ['Bill', (b) => html`<a href="#/spending/bills/${String(b.id)}">${b.vendor}</a><div class="muted">${b.number}${b.documents ? '' : ', no file yet'}</div>`],
    ['Date', (b) => b.billed_on], ['Pay by', (b) => html`${b.due_on}${b.late ? html` ${pill('late')}` : ''}`], ['State', (b) => pill(b.state)],
    ['Amount', (b) => money(b.amount, b.currency), 'num'], ['Still owed', (b) => (Number(b.owed) ? money(b.owed) : ''), 'num'],
  ];
  show(host, html`${nav('bills')}
    <p class="muted">Someone pays at the bank and records it here. The platform pays nobody and keeps no bank details.</p>
    ${panel(`To pay (${owed.total})`, table(columns, owed.items, 'Nothing to pay.'), can('spending.write') ? html`<div class="inline-actions">${button('read', 'Read from a PDF')}${button('add', 'Record a bill', {}, 'primary')}</div>` : '')}
    ${panel(`All bills (${all.total})`, table(columns, all.items, 'No bills yet.'), button('export', 'Spreadsheet for the accountant'))}`, {
    add: () => addBill(choices),
    read: () => readBill(choices),
    export: () => ask('Spreadsheet for the accountant', [
      { name: 'start', label: 'Bills dated from', type: 'date', required: true, value: `${today().slice(0, 8)}01` }, { name: 'end', label: 'Until', type: 'date', required: true, value: today() },
    ], (v) => download(`${S}/bills/export?start=${v.start}&end=${v.end}`, `bills-${v.start}-${v.end}.csv`), 'Download'),
  });
}

async function renderBill(host, id) {
  const url = `${S}/bills/${id}`;
  const [b, choices] = await Promise.all([api.get(url), api.get(`${S}/choices`)]);
  const writer = can('spending.write');
  const payer = can('finance.write');
  const cash = (v) => money(v, b.currency);
  const approved = b.state === 'approved' || (b.state === 'recorded' && b.approval?.state === 'approved');
  const asked = b.state === 'recorded' && b.approval?.state === 'pending';
  const send = async (method, path, body, done) => { await api[method](`${url}${path}`, body); if (done) toast(done); reload(); };
  show(host, html`${nav('bills')}
    ${panel(html`${b.vendor}, ${b.number} ${pill(b.state)} ${b.late ? pill('late') : ''}`, html`${facts([
      ['Amount', cash(b.amount)], ['Of which tax', b.tax && cash(b.tax)], ['Still owed', cash(b.owed)], ['Date', b.billed_on], ['Pay by', b.due_on],
      ['Purchase', b.purchase && html`<a href="#/spending/purchases/${String(b.purchase.id)}">${b.purchase.name}</a>`], ['Monthly cost', b.monthly_cost?.name], ...chargedTo(b.charged_to),
      ['On the grant', b.grant_expense_id && 'Charged to it'], ['Note', b.note], ['Recorded by', b.recorded_by], ['Void because', b.void_reason],
    ])}${can('tax.read') && b.state !== 'void' ? html`<p><a href="#/tax/bills/${String(b.id)}">GST and TDS of this bill</a></p>` : ''}${said(b.approval)}${asked ? html`<p class="muted">Waiting for someone who may approve spending.</p>` : ''}
    ${b.grant_problem ? html`<div class="banner warn"><strong>Paid, but not on the grant.</strong> ${b.grant_problem}</div>` : ''}`, html`<div class="inline-actions">
      ${writer && b.state === 'recorded' ? html`${button('edit', 'Edit')}${approved || asked ? '' : button('approval', 'Make it payable', {}, 'small primary')}` : ''}
      ${payer && approved ? button('pay', 'I paid it', {}, 'small primary') : ''}${writer && b.grant_problem ? button('charge', 'Try the grant again') : ''}
      ${writer && ['recorded', 'approved'].includes(b.state) && !Number(b.paid) ? button('void', 'Void it') : ''}</div>`)}
    ${panel('Files', table([
      ['File', (f) => f.filename], ['Added', (f) => html`${dateTime(f.added_at)}<div class="muted">${f.added_by}</div>`], ['', (f) => button('get', 'Download', { id: f.id, name: f.filename })],
    ], b.files, 'Attach the bill or receipt. It is needed before payment.'), writer && b.state !== 'void' ? button('attach', 'Attach file') : '')}
    ${panel('Payments', table([
      ['Date', (p) => p.paid_on], ['Amount', (p) => (p.undone_at ? html`<s>${cash(p.amount)}</s><div class="muted">${p.undone_reason}</div>` : cash(p.amount)), 'num'],
      ['Bank reference', (p) => p.bank_reference], ['Paid to', (p) => p.paid_to ?? b.vendor], ['Recorded by', (p) => p.recorded_by],
      ['', (p) => payer && !p.undone_at && !b.grant_expense_id && button('undo', 'Entered by mistake', { id: p.id })],
    ], b.payments, 'Not paid yet.'))}`, {
    edit: () => ask('Edit bill', billFields(choices, b, !b.purchase_id), (v) => send('patch', '', v)),
    approval: async () => {
      const { approval } = await api.post(`${url}/request-approval`);
      toast(approval ? 'Sent for approval' : 'Its approved order covers it. It can be paid.');
      reload();
    },
    pay: () => ask('Record a payment', [
      { name: 'amount', label: 'Amount paid', required: true, value: (Number(b.owed) - Number(b.tds_kept)).toFixed(2), hint: Number(b.tds_kept) ? `${cash(b.tds_kept)} TDS is kept back for the tax office.` : '' }, { name: 'paid_on', label: 'Paid on', type: 'date', required: true, value: today() },
      { name: 'bank_reference', label: 'Bank reference', required: true }, { name: 'paid_to', label: 'Paid to, if not the vendor', hint: 'Such as a colleague who paid it. TDS is recorded with its challan, under GST and TDS.' },
    ], (v) => send('post', '/payments', v)),
    charge: () => send('post', '/charge-to-grant'),
    void: () => ask('Void this bill', reasonField, (v) => send('post', '/void', v), 'Void it'),
    attach: () => ask('Attach file', [{ name: 'file', label: 'File, up to 15 MB', type: 'file', required: true }], async ({ file }) => {
      await api.upload(`${url}/files`, file, { filename: file.name });
      reload();
    }, 'Attach'),
    get: ({ id: fid, name }) => download(`${url}/files/${fid}`, name),
    undo: ({ id: pid }) => ask('Undo this payment', reasonField, (v) => send('post', `/payments/${pid}/undo`, v), 'Undo it'),
  });
}

/* -- cash and runway ------------------------------------------------------------------------ */

const KINDS = { bill: 'Bill', order: 'On order', milestone: 'Planned milestone' };
const costFields = (v = {}) => [
  { name: 'name', label: 'Cost', required: true, value: v.name, hint: 'Such as Salaries, Rent or Cloud servers.' }, { name: 'amount', label: 'Each month', required: true, value: v.amount },
  { name: 'currency', label: 'Currency', required: true, value: v.currency ?? 'INR' }, { name: 'starts_on', label: 'From', type: 'date', required: true, value: v.starts_on ?? `${today().slice(0, 8)}01` },
  { name: 'ends_on', label: 'Until', type: 'date', value: v.ends_on, clear: true },
];

async function renderCash(host) {
  const [ahead, balances, costs] = await Promise.all([api.get(`${S}/outlook`), api.get(`${S}/balances`), api.get(`${S}/monthly-costs`)]);
  const writer = can('finance.write');
  const one = (h) => {
    const cash = (v) => money(v, h.currency);
    return html`${panel(`Cash and runway, ${h.currency}`, html`
      ${facts([
        ['Cash now', cash(h.cash)], ['Money lasts', h.runway_months ? `${h.runway_months} months, until ${h.runs_out}` : `More than ${h.horizon} months on recorded costs`],
        ['Bank balance', `${cash(h.balance.amount)} on ${h.balance.on} (${h.balance.source})`], ['Received since', cash(h.arrived_since)], ['Paid since', cash(h.paid_since)],
        ['Average paid in a month', h.past_monthly_spend && `${cash(h.past_monthly_spend)}, last whole months`],
      ])}
      ${h.warnings.length ? html`<ul class="gaps">${h.warnings.map((w) => html`<li>${w}</li>`)}</ul>` : ''}
      ${table([
        ['Month', (m) => m.month], ['Bills', (m) => money(m.bills), 'num'], ['On order', (m) => money(m.orders), 'num'], ['Milestones', (m) => money(m.milestones), 'num'],
        ['Monthly costs', (m) => money(m.monthly), 'num'], ['Left at the end', (m) => (m.left.startsWith('-') ? html`${money(m.left)} ${pill('run out')}` : money(m.left)), 'num'],
      ], h.months.slice(0, 12))}`)}
      ${h.coming.length ? panel('What is counted', table([
        ['Cost', (c) => html`<a href="${c.link}">${c.label}</a>`], ['Kind', (c) => KINDS[c.kind]], ['When', (c) => c.on], ['Amount', (c) => cash(c.amount), 'num'],
      ], h.coming)) : ''}
      ${h.not_counted.length ? panel('Agreed, but not received and not counted', table([
        ['From', (c) => c.label], ['Expected', (c) => c.on], ['Amount', (c) => cash(c.amount), 'num'],
      ], h.not_counted)) : ''}`;
  };
  show(host, html`${nav('cash')}<p class="muted">${ahead.note}</p>
    ${ahead.currencies.map(one)}
    ${ahead.currencies.length ? '' : html`<div class="banner info">Record what the company's bank accounts hold together to see how long the money lasts. After that it follows every bill, order and plan by itself.</div>`}
    ${ahead.without_balance.length ? html`<div class="banner warn">Costs in ${ahead.without_balance.join(', ')} are in nobody's runway, because no balance in that currency is recorded.</div>` : ''}
    ${panel('Bank balances', table([
      ['End of', (b) => b.on], ['All accounts together', (b) => money(b.amount, b.currency), 'num'], ['Read from', (b) => b.source], ['Recorded by', (b) => b.recorded_by],
    ], balances.items, 'None yet.'), writer ? button('balance', 'Record a balance', {}, 'primary') : '')}
    ${panel('Costs every month', html`${table([
      ['Cost', (c) => c.name], ['Each month', (c) => money(c.amount, c.currency), 'num'], ['From', (c) => c.starts_on], ['Until', (c) => c.ends_on],
      ['', (c) => writer && button('cost', 'Edit', { id: c.id })],
    ], costs.items, 'None yet. Without salaries and rent the runway looks too long.')}<p class="hint">These are expectations. Record the bill each month to replace that month's expectation with what was really spent.</p>`,
    writer ? button('cost', 'Add monthly cost') : '')}`, {
    balance: () => ask('Record a balance', [
      { name: 'on', label: 'At the end of', type: 'date', required: true, value: today() }, { name: 'amount', label: 'All accounts together', required: true },
      { name: 'currency', label: 'Currency', required: true, value: 'INR' }, { name: 'source', label: 'Read from', required: true, hint: 'Such as the bank statement. Never enter passwords or PINs here.' },
    ], async (v) => { await api.post(`${S}/balances`, v); reload(); }),
    cost: ({ id }) => {
      const cost = costs.items.find((c) => c.id === id);
      ask(cost ? 'Edit monthly cost' : 'Add monthly cost', costFields(cost), async (v) => {
        await (cost ? api.patch(`${S}/monthly-costs/${id}`, v) : api.post(`${S}/monthly-costs`, v));
        reload();
      });
    },
  });
}
