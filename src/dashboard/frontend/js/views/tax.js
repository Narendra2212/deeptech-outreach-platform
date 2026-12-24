/* Tax: GST and TDS working papers for the accountant.
   Sorts, adds up and compares. It files nothing and decides no tax question. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';
import { said } from './projects.js';

const T = '/api/tax';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const lastMonth = () => { const d = new Date(); d.setDate(0); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; };
const nav = (tab) => html`<h1>GST and TDS</h1>${subtabs('tax', ['papers', 'bills', 'portal', 'invoices', 'tds', 'rates', 'setup'], tab)}`;
const some = (v) => (Number(v) ? money(v) : '');
const reason = [{ name: 'reason', label: 'Why', type: 'textarea', required: true }];
const HEADS = [['cgst', 'CGST'], ['sgst', 'SGST'], ['igst', 'IGST'], ['cess', 'Cess']];
const heads = HEADS.map(([key, name]) => [name, (r) => some(r[key]), 'num']);

export async function renderTax(host, [tab = 'papers', id] = []) {
  if (tab === 'papers' && Number(id)) await renderPaper(host, id);
  else if (tab === 'bills' && Number(id)) await renderBill(host, id);
  else await ({ bills: renderBills, portal: renderPortal, invoices: renderInvoices, tds: renderTds, rates: renderRates, setup: renderSetup }[tab] ?? renderPapers)(host);
}

/* -- monthly papers ------------------------------------------------------------- */

async function renderPapers(host) {
  const [{ items }, { waiting, profile, note }] = await Promise.all([api.get(`${T}/papers`), api.get(T)]);
  const writer = can('tax.write');
  const owed = Object.entries(waiting.tds_to_pay);
  show(host, html`${nav('papers')}<p class="muted">${note}</p>
    ${profile ? '' : html`<div class="banner info">Start under <a href="#/tax/setup">setup</a> with the company's GSTIN and TAN. Your accountant has them.</div>`}
    ${panel('Waiting', facts([
      ['Bills without confirmed tax details', html`<a href="#/tax/bills">${String(waiting.bills_to_confirm)}</a>`],
      ['On the portal without a bill', html`<a href="#/tax/portal">${String(waiting.portal.no_bill)}</a>`], ['Different on the portal', html`<a href="#/tax/portal">${String(waiting.portal.differs)}</a>`],
      ['TDS to pay to the tax office', owed.length ? owed.map(([m, v]) => html`<div><a href="#/tax/tds">${m}: ${money(v, 'INR')}</a></div>`) : 'None'],
      ['Customers owe', html`<a href="#/tax/invoices">${money(waiting.customers_owe, 'INR')}</a>`], ['Rates to confirm', html`<a href="#/tax/rates">${String(waiting.rates_to_confirm)}</a>`],
    ]))}
    ${panel('Monthly papers', table([
      ['Month', (p) => html`<a href="#/tax/papers/${String(p.id)}">${p.period}</a>`], ['Tax', (p) => p.kind.toUpperCase()], ['State', (p) => pill(p.state)],
      ['Open questions', (p) => String(p.questions), 'num'], ['Approved by', (p) => p.closed_by],
    ], items, 'None yet. Last month is prepared each morning once the setup is filled in.'), writer ? button('make', 'Prepare a month', {}, 'primary') : '')}`, {
    make: () => ask('Prepare a month', [
      { name: 'kind', label: 'Tax', required: true, options: [['gst', 'GST'], ['tds', 'TDS']] }, { name: 'period', label: 'Month', type: 'month', required: true, value: lastMonth() },
    ], async (v) => { window.location.hash = `#/tax/papers/${(await api.post(`${T}/papers`, v)).id}`; }, 'Prepare'),
  });
}

async function renderPaper(host, id) {
  const url = `${T}/papers/${id}`;
  const p = await api.get(url);
  const c = p.content;
  const writer = can('tax.write') && p.state === 'draft';
  const approved = p.approval?.state === 'approved';
  const rows = (list) => table([
    ['Date', (r) => r.on], ['Document', (r) => html`${r.bill_id ? html`<a href="#/tax/bills/${String(r.bill_id)}">${r.number}</a>` : r.number}<div class="muted">${r.name}</div>`],
    ['GSTIN', (r) => r.gstin], ['Taxable', (r) => money(r.taxable), 'num'], ...heads,
  ], list, 'None.');
  const gst = () => html`${panel('Totals', table([
    ['', (r) => r[0]], ['Taxable', (r) => some(r[1].taxable), 'num'], ...HEADS.map(([k, n]) => [n, (r) => money(r[1][k]), 'num']),
  ], [['Charged on sales', c.charged], ['Credit found on the portal', c.credit], ['Charged less credit', c.difference], ['Owed under reverse charge', c.reverse_charge]]))}
    ${panel('Invoices issued', rows(c.invoices))}${panel('Credits', rows(c.credits))}${panel('Reverse charge', rows(c.reverse))}
    ${panel('Eligible, and the vendor has not reported it yet', rows(c.not_reported_yet))}`;
  const tds = () => html`${panel('Totals', html`${facts([['Deducted', money(c.deducted, 'INR')], ['Paid to the tax office', money(c.deposited, 'INR')]])}${table([
    ['Section or code', (r) => r[0]], ['Base', (r) => money(r[1].base), 'num'], ['TDS', (r) => money(r[1].tax), 'num'],
  ], Object.entries(c.by_code), 'Nothing was deducted.')}`)}
    ${panel('Bills', table([
      ['Bill', (r) => html`<a href="#/tax/bills/${String(r.bill_id)}">${r.number}</a><div class="muted">${r.name}</div>`], ['Code', (r) => r.code], ['Deducted on', (r) => r.on],
      ['Base', (r) => money(r.base), 'num'], ['TDS', (r) => money(r.tax), 'num'], ['Challan', (r) => r.challan],
    ], c.bills, 'None.'))}`;
  const send = async (path, body, done) => { await api.post(`${url}${path}`, body); if (done) toast(done); reload(); };
  show(host, html`${nav('papers')}
    ${panel(html`${p.kind.toUpperCase()}, ${p.period} ${pill(p.state)}`, html`<p class="muted">${c.note}</p>${said(p.approval)}
      ${p.state === 'final' ? html`<p>Approved by ${p.closed_by}. The month is closed to changes.</p>` : ''}
      ${c.questions.length ? html`<h3>Open questions</h3><ul class="gaps">${c.questions.map((q) => html`<li>${q}</li>`)}</ul>` : html`<p>No open questions.</p>`}`,
    html`<div class="inline-actions">${button('file', 'Spreadsheet')}
      ${writer ? html`${button('again', 'Work it out again')}${approved ? button('close', 'Close the month', {}, 'small primary') : button('ask', 'Ask the accountant to approve', {}, 'small primary')}` : ''}
      ${can('tax.approve') && p.state === 'final' ? button('reopen', 'Open the month again') : ''}</div>`)}
    ${p.kind === 'gst' ? gst() : tds()}`, {
    file: () => download(`${url}/export`, `${p.kind}-${p.period}.csv`),
    again: async () => { await api.post(`${T}/papers`, { kind: p.kind, period: p.period }); reload(); },
    ask: () => send('/request-approval', undefined, 'Sent for approval'),
    close: () => send('/close', undefined, 'The month is closed'),
    reopen: () => ask('Open the month again', reason, (v) => send('/reopen', v), 'Open'),
  });
}

/* -- bills ------------------------------------------------------------------------ */

async function renderBills(host) {
  const [todo, all] = await Promise.all([api.get(`${T}/bills`, { to_confirm: true }), api.get(`${T}/bills`)]);
  const columns = [
    ['Bill', (b) => html`<a href="#/tax/bills/${String(b.id)}">${b.vendor}</a><div class="muted">${b.number}</div>`], ['Date', (b) => b.billed_on], ['Amount', (b) => money(b.amount, b.currency), 'num'],
    ['GST', (b) => some(b.details?.gst), 'num'], ['Credit', (b) => (b.details?.is_confirmed ? pill(b.details.credit) : '')], ['TDS', (b) => (Number(b.details?.tds_amount) ? money(b.details.tds_amount) : words(b.details?.tds)), 'num'],
    ['', (b) => (b.details?.is_confirmed ? '' : b.details ? pill('suggested') : pill('to check'))],
  ];
  show(host, html`${nav('bills')}<p class="muted">Suggestions come from the GST portal and the vendor's earlier bills. A person confirms each one.</p>
    ${panel(`To confirm (${todo.total})`, table(columns, todo.items, 'Every bill is confirmed.'))}${panel(`All bills (${all.total})`, table(columns, all.items, 'No bills yet.'))}`);
}

const SUPPLY = [['taxed', 'GST is charged on it'], ['reverse_charge', 'Reverse charge: the company owes the GST'], ['not_taxed', 'Exempt or outside GST'], ['unregistered', 'The vendor is not registered']];

async function renderBill(host, id) {
  const [b, { states }, { items: rates }] = await Promise.all([api.get(`${T}/bills/${id}`), api.get(T), api.get(`${T}/rates`)]);
  const d = b.details ?? {};
  const codes = rates.filter((r) => r.kind === 'tds' && r.confirmed_at);
  show(host, html`${nav('bills')}
    ${panel(html`${b.vendor}, ${b.number} ${b.details ? pill(d.is_confirmed ? 'confirmed' : 'suggested') : pill('to check')}`, html`${facts([
      ['Bill', html`<a href="#/spending/bills/${String(b.id)}">Open the bill</a>`], ['Date', b.billed_on], ['Amount', money(b.amount, b.currency)], ['Tax on the bill', b.tax && money(b.tax, b.currency)],
      ['Suggested from', d.basis], ['Under GST', Object.fromEntries(SUPPLY)[d.supply]], ['Vendor GSTIN', d.vendor_gstin], ['Place of supply', d.place && states[d.place]], ['HSN or SAC', d.hsn_sac],
      ['Taxable value', some(d.taxable)], ...HEADS.map(([k, n]) => [n, some(d[k])]), ['Credit', d.credit && html`${pill(d.credit)} ${d.credit_reason}`],
      ['TDS', d.tds && html`${words(d.tds)} ${d.code} ${Number(d.tds_amount) ? money(d.tds_amount, 'INR') : ''}`], ['TDS deducted on', d.tds_on], ['About the TDS', d.tds_reason], ['Challan', d.challan],
    ])}${b.year ? html`<p class="muted">This financial year under ${d.code}: ${money(b.year.total, 'INR')}.${b.year.over.length ? html` ${pill('over the limit')} for ${b.year.over.join(' and ')}.` : ''}</p>` : ''}`,
    can('tax.write') ? button('edit', d.is_confirmed ? 'Change' : 'Check and confirm', {}, 'small primary') : '')}
    ${b.portal.length ? panel('On the GST portal', table([
      ['Month', (e) => e.period], ['State', (e) => html`${pill(e.state)}<div class="muted">${e.note}</div>`], ['Taxable', (e) => money(e.taxable), 'num'], ...heads,
    ], b.portal)) : ''}`, {
    edit: () => ask('Tax details of this bill', [
      { name: 'supply', label: 'Under GST', required: true, value: d.supply, options: SUPPLY }, { name: 'vendor_gstin', label: "Vendor's GSTIN", value: d.vendor_gstin },
      { name: 'place', label: 'Place of supply', value: d.place, options: Object.entries(states).sort() }, { name: 'hsn_sac', label: 'HSN or SAC code', value: d.hsn_sac },
      { name: 'taxable', label: 'Taxable value', value: d.taxable }, ...HEADS.map(([k, n]) => ({ name: k, label: n, value: d[k] })),
      { name: 'credit', label: 'Input tax credit', value: d.credit ?? 'undecided', required: true, options: ['undecided', 'eligible', 'blocked'], hint: 'Ask your accountant when in doubt.' }, { name: 'credit_reason', label: 'Why it is blocked', value: d.credit_reason },
      { name: 'tds', label: 'TDS', value: d.tds ?? 'undecided', required: true, options: ['undecided', 'deduct', 'not_needed'] },
      { name: 'tds_rate_id', label: 'TDS rate', whole: true, value: d.tds_rate_id, options: codes.map((r) => [r.id, `${r.code}, ${r.description}, ${Number(r.percent)}%`]), hint: 'Only confirmed rates are listed. Choose one even if none is needed, and the yearly limit is watched.' },
      { name: 'tds_base', label: 'TDS is worked out on', value: d.tds_base, hint: 'Empty means the taxable value.' }, { name: 'tds_percent', label: 'Another percentage, if not the rate', value: d.tds === 'deduct' && d.tds_reason ? d.tds_percent : '' },
      { name: 'tds_on', label: 'Deducted on', type: 'date', value: d.tds_on }, { name: 'tds_reason', label: 'Why none, or why another percentage', value: d.tds_reason },
    ], async (v) => { await api.put(`${T}/bills/${id}`, v); toast('Confirmed'); reload(); }, 'Confirm'),
  });
}

/* -- the portal -------------------------------------------------------------------------- */

async function renderPortal(host) {
  const { items, total } = await api.get(`${T}/portal`);
  const writer = can('tax.write');
  show(host, html`${nav('portal')}<p class="muted">What vendors reported to the GST portal, compared with the bills recorded here. Download the GSTR-2B as JSON from the portal yourself. Never enter the portal's password here.</p>
    ${panel(`GSTR-2B (${total})`, table([
      ['Month', (e) => e.period], ['Document', (e) => html`${e.bill_id ? html`<a href="#/tax/bills/${String(e.bill_id)}">${e.number}</a>` : e.number}<div class="muted">${e.vendor}, ${e.gstin}</div>`], ['Date', (e) => e.dated],
      ['Taxable', (e) => money(e.taxable), 'num'], ...heads, ['State', (e) => html`${pill(e.state)}<div class="muted">${e.note}</div>`],
      ['', (e) => writer && (e.state === 'settled' ? button('open', 'Open again', { id: e.id }) : e.state !== 'matched' && button('settle', 'Leave it', { id: e.id }))],
    ], items, 'No statement read yet.'), writer ? button('read', 'Read a GSTR-2B file', {}, 'primary') : '')}`, {
    read: () => ask('Read a GSTR-2B file', [{ name: 'file', label: 'The JSON file', type: 'file', required: true }], async ({ file }) => {
      const r = await api.upload(`${T}/portal`, file, { filename: file.name });
      toast(`${r.period}: ${r.matched} matched, ${r.differs} differ, ${r.no_bill} without a bill${r.not_read.length ? `. Not read: ${r.not_read.join(', ')}` : ''}`);
      reload();
    }, 'Read it'),
    settle: ({ id }) => ask('Leave this one', reason, async (v) => { await api.post(`${T}/portal/${id}/settle`, v); reload(); }),
    open: async ({ id }) => { await api.post(`${T}/portal/${id}/reopen`); reload(); },
  });
}

/* -- invoices ------------------------------------------------------------------------------- */

async function renderInvoices(host) {
  const [{ items, total }, { states }] = await Promise.all([api.get(`${T}/invoices`), api.get(T)]);
  const writer = can('tax.write');
  show(host, html`${nav('invoices')}<p class="muted">A copy of the invoices issued in the accounts, so that GST and unpaid money can be followed. This page issues no invoice.</p>
    ${panel(`Invoices (${total})`, table([
      ['Invoice', (i) => html`${i.number}<div class="muted">${i.customer}</div>`], ['Date', (i) => i.issued_on], ['State', (i) => (i.state === 'issued' ? (Number(i.left) ? (i.due_on && i.due_on < today() ? pill('late') : 'Owed') : pill('paid')) : pill(i.state))],
      ['GST', (i) => some(i.gst), 'num'], ['Total', (i) => money(i.total), 'num'], ['Still owed', (i) => some(i.left), 'num'],
      ['', (i) => writer && i.state === 'issued' && html`<div class="inline-actions">${Number(i.left) && can('finance.write') ? button('paid', 'Money arrived', { id: i.id }) : ''}${i.receipts.some((r) => !r.undone_at) ? button('undo', 'Undo last receipt', { id: i.id }) : button('cancel', 'Cancel', { id: i.id })}</div>`],
    ], items, 'None yet.'), writer ? button('add', 'Copy an invoice', {}, 'primary') : '')}`, {
    add: () => ask('Copy an invoice', [
      { name: 'number', label: 'Invoice number', required: true }, { name: 'issued_on', label: 'Date', type: 'date', required: true, value: today() }, { name: 'due_on', label: 'To be paid by', type: 'date' },
      { name: 'customer', label: 'Customer', required: true }, { name: 'customer_gstin', label: "Customer's GSTIN" }, { name: 'place', label: 'Place of supply', required: true, options: Object.entries(states).sort() },
      { name: 'hsn_sac', label: 'HSN or SAC code' }, { name: 'taxable', label: 'Taxable value', required: true }, ...HEADS.map(([name, label]) => ({ name, label })),
    ], async (v) => { await api.post(`${T}/invoices`, v); reload(); }),
    paid: ({ id }) => ask('Money arrived', [
      { name: 'amount', label: 'Amount in the bank', required: true, value: items.find((i) => i.id === id).left }, { name: 'withheld', label: 'TDS the customer kept back' },
      { name: 'received_on', label: 'Received on', type: 'date', required: true, value: today() }, { name: 'bank_reference', label: 'Bank reference', required: true },
    ], async (v) => { await api.post(`${T}/invoices/${id}/receipts`, v); reload(); }),
    undo: ({ id }) => ask('Undo the last receipt', reason, async (v) => {
      const last = items.find((i) => i.id === id).receipts.filter((r) => !r.undone_at).at(-1);
      await api.post(`${T}/invoices/${id}/receipts/${last.id}/undo`, v);
      reload();
    }, 'Undo it'),
    cancel: ({ id }) => ask('Cancel this invoice', reason, async (v) => { await api.post(`${T}/invoices/${id}/cancel`, v); reload(); }, 'Cancel it'),
  });
}

/* -- TDS -------------------------------------------------------------------------------------- */

async function renderTds(host) {
  const [{ items }, { waiting }] = await Promise.all([api.get(`${T}/deposits`), api.get(T)]);
  const writer = can('tax.write') && can('finance.write');
  const owed = Object.entries(waiting.tds_to_pay).map(([period, tax]) => ({ period, tax }));
  show(host, html`${nav('tds')}<p class="muted">Pay the challan on the tax portal yourself, then record it here. Each bill's TDS then counts as paid.</p>
    ${panel('To pay to the tax office', table([
      ['Deducted in', (o) => o.period], ['TDS', (o) => money(o.tax, 'INR'), 'num'], ['', (o) => writer && button('paid', 'I paid it', o, 'small primary')],
    ], owed, 'Nothing waits.'), button('export', 'Quarter for the return'))}
    ${panel('Challans', table([
      ['Challan', (d) => html`${d.challan}<div class="muted">${d.bsr_code}</div>`], ['Month', (d) => d.period], ['Paid on', (d) => d.paid_on], ['TDS', (d) => money(d.tax), 'num'], ['Interest and fees', (d) => some(d.extra), 'num'],
      ['', (d) => (d.undone_at ? html`<span class="muted">Undone: ${d.undone_reason}</span>` : writer && button('undo', 'Entered by mistake', { id: d.id }))],
    ], items, 'None yet.'))}`, {
    paid: (o) => ask(`TDS of ${o.period}`, [
      { name: 'tax', label: 'TDS on the challan', required: true, value: o.tax }, { name: 'extra', label: 'Interest and late fees' }, { name: 'paid_on', label: 'Paid on', type: 'date', required: true, value: today() },
      { name: 'challan', label: 'Challan number', required: true }, { name: 'bsr_code', label: 'BSR code' }, { name: 'bank_reference', label: 'Bank reference' },
    ], async (v) => { await api.post(`${T}/deposits`, { ...v, period: o.period }); reload(); }),
    undo: ({ id }) => ask('Undo this challan', reason, async (v) => { await api.post(`${T}/deposits/${id}/undo`, v); reload(); }, 'Undo it'),
    export: () => ask('Quarter for the return', [{ name: 'on', label: 'Any day in the quarter', type: 'date', required: true, value: today() }], (v) => download(`${T}/tds-export?on=${v.on}`, `tds-${v.on}.csv`), 'Download'),
  });
}

/* -- rates and setup ---------------------------------------------------------------------------- */

async function renderRates(host) {
  const { items } = await api.get(`${T}/rates`);
  const writer = can('tax.write');
  show(host, html`${nav('rates')}<p class="muted">The platform brings no rates of its own, because they change. One person enters a rate with its official source, and a second person confirms it.</p>
    ${panel('Rates', table([
      ['Tax', (r) => r.kind.toUpperCase()], ['Code', (r) => html`${r.code}<div class="muted">${r.description}</div>`], ['Percent', (r) => `${Number(r.percent)}%`, 'num'],
      ['Nothing below', (r) => html`${r.single_limit ? html`<div>${money(r.single_limit)} a bill</div>` : ''}${r.yearly_limit ? html`<div>${money(r.yearly_limit)} a year</div>` : ''}`],
      ['Applies', (r) => `${r.starts_on} to ${r.ends_on ?? 'now'}`], ['Source', (r) => html`<a href="${r.source_url}" target="_blank" rel="noopener noreferrer">source</a>`],
      ['', (r) => (r.confirmed_at ? html`${pill('confirmed')}<div class="muted">${r.confirmed_by}</div>${writer && !r.ends_on ? button('end', 'It has ended', { id: r.id }) : ''}`
        : html`${pill('to check')}<div class="inline-actions">${can('tax.approve') ? button('confirm', 'Confirm', { id: r.id }, 'small primary') : ''}${writer ? button('drop', 'Remove', { id: r.id }) : ''}</div>`)],
    ], items, 'None yet.'), writer ? button('add', 'Add a rate', {}, 'primary') : '')}`, {
    add: () => ask('Add a rate', [
      { name: 'kind', label: 'Tax', required: true, options: [['tds', 'TDS'], ['gst', 'GST']] }, { name: 'code', label: 'HSN or SAC, or the TDS section or payment code', required: true }, { name: 'description', label: 'What it is for', required: true },
      { name: 'percent', label: 'Percent', required: true }, { name: 'single_limit', label: 'No TDS up to, for one bill' }, { name: 'yearly_limit', label: 'No TDS up to, for the year' },
      { name: 'starts_on', label: 'Applies from', type: 'date', required: true }, { name: 'ends_on', label: 'Until', type: 'date' }, { name: 'source_url', label: 'Official source', required: true, hint: 'The page on a government site where it is written.' },
    ], async (v) => { await api.post(`${T}/rates`, v); reload(); }),
    confirm: async ({ id }) => { await api.post(`${T}/rates/${id}/confirm`); reload(); },
    end: ({ id }) => ask('This rate has ended', [{ name: 'ends_on', label: 'Last day', type: 'date', required: true }], async (v) => { await api.post(`${T}/rates/${id}/end`, v); reload(); }),
    drop: async ({ id }) => { await api.del(`${T}/rates/${id}`); reload(); },
  });
}

async function renderSetup(host) {
  const { profile: p, obligations, states } = await api.get(T);
  const duties = obligations.map((o) => [o.id, o.name]);
  const name = Object.fromEntries(duties);
  show(host, html`${nav('setup')}
    ${panel("The company's registrations", p ? facts([
      ['Registered name', p.legal_name], ['GSTIN', p.gstin && `${p.gstin}, ${states[p.gstin.slice(0, 2)]}`], ['Registered since', p.gst_from], ['TAN', p.tan],
      ['GST papers go to', name[p.gst_obligation_id]], ['TDS papers go to', name[p.tds_obligation_id]], ['Last changed', `${dateTime(p.updated_at)} by ${p.updated_by}`],
    ]) : html`<p class="empty">Nothing entered yet.</p>`, can('tax.write') ? button('edit', p ? 'Change' : 'Fill in', {}, 'primary') : '')}`, {
    edit: () => ask("The company's registrations", [
      { name: 'legal_name', label: 'Registered name', required: true, value: p?.legal_name }, { name: 'gstin', label: 'GSTIN', value: p?.gstin, clear: true, hint: 'Leave empty until the company is registered.' },
      { name: 'gst_from', label: 'Registered for GST since', type: 'date', value: p?.gst_from, clear: true }, { name: 'tan', label: 'TAN', value: p?.tan, clear: true },
      { name: 'gst_obligation_id', label: 'Compliance item for the GST return', whole: true, value: p?.gst_obligation_id, clear: true, options: duties, hint: 'A finished paper is attached to its next date.' },
      { name: 'tds_obligation_id', label: 'Compliance item for TDS', whole: true, value: p?.tds_obligation_id, clear: true, options: duties },
    ], async (v) => { await api.put(`${T}/profile`, v); reload(); }),
  });
}
