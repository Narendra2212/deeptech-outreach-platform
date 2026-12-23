/* ERPNext: documents, approvals to submit them, and its reports. */

import { api, money } from '../api.js';
import { can, button, facts, html, pill, reload, show, table, words } from '../ui.js';
import { toast } from '../app.js';

const STATES = ['draft', 'submitted', 'cancelled'];
const cell = (value) => (value === null || value === undefined ? '' : String(value));

export async function renderErp(host, [kind, name] = []) {
  const status = await api.get('/api/erp/status');
  if (!status.connected) {
    show(host, html`<h1>Operations</h1><div class="banner warn">${status.detail}
      ${can('settings.write') ? html`<a href="#/settings">Settings</a>` : ''}</div>`);
    return;
  }
  const chosen = kind ?? status.doctypes[0] ?? status.reports[0];
  const nav = html`<div class="panel-head"><h1>Operations</h1>
      <a href="${status.url}" target="_blank" rel="noopener noreferrer">Open ERPNext</a></div>
    <nav class="subtabs">${status.doctypes.concat(status.reports).map(
      (d) => html`<a href="#/erp/${d}" class="${d === chosen ? 'active' : ''}">${d}</a>`,
    )}</nav>`;
  if (!chosen) show(host, html`${nav}<p class="empty">Your role has nothing to show here.</p>`);
  else if (status.reports.includes(chosen)) await renderReport(host, nav, chosen);
  else if (name) await renderDocument(host, nav, chosen, name, status.controlled.includes(chosen));
  else await renderList(host, nav, chosen);
}

async function renderList(host, nav, doctype) {
  const { items, fields } = await api.get(`/api/erp/documents/${encodeURIComponent(doctype)}`);
  show(host, html`${nav}<div class="panel"><h2>${doctype}</h2>${table(
    [
      ['Name', (r) => html`<a href="#/erp/${doctype}/${encodeURIComponent(r.name)}">${r.name}</a>`],
      ['', (r) => pill(STATES[r.docstatus])],
      ...fields.map((f) => [words(f), (r) => cell(r[f])]),
    ],
    items,
    `ERPNext has no ${doctype} yet.`,
  )}</div>`);
}

async function renderDocument(host, nav, doctype, name, controlled) {
  const path = `/api/erp/documents/${encodeURIComponent(doctype)}/${encodeURIComponent(name)}`;
  const doc = await api.get(path);
  const simple = Object.entries(doc).filter(
    ([k, v]) => !Array.isArray(v) && v !== null && v !== '' && v !== 0 && !k.startsWith('_') && k !== 'doctype',
  );
  const rows = doc.items ?? doc.accounts ?? [];
  const columns = ['item_code', 'account', 'qty', 'rate', 'amount', 'debit', 'credit', 'warehouse'].filter(
    (c) => rows.some((r) => r[c]),
  );
  show(
    host,
    html`${nav}<div class="panel"><div class="panel-head"><h2>${doctype} ${doc.name} ${pill(STATES[doc.docstatus])}</h2>
      ${controlled && doc.docstatus === 0
        ? html`<div class="inline-actions">${button('ask', 'Request approval to submit')}
            ${button('submit', 'Submit', {}, 'small primary')}</div>`
        : ''}</div>
      ${rows.length ? table(columns.map((c) => [words(c), (r) => cell(r[c])]), rows) : ''}
      <details><summary>All fields</summary>${facts(simple.map(([k, v]) => [words(k), cell(v)]))}</details></div>`,
    {
      ask: async () => {
        await api.post(`${path}/request-submit`);
        toast('Approval requested for this exact version');
      },
      submit: async () => {
        await api.post(`${path}/submit`);
        toast(`${name} submitted`);
        reload();
      },
    },
  );
}

async function renderReport(host, nav, name) {
  const report = await api.get(`/api/erp/reports/${encodeURIComponent(name)}`);
  const numeric = (c) => ['Currency', 'Float', 'Int', 'Percent'].includes(c.type);
  // ERPNext sends report amounts as JSON numbers, so there is no exact string to keep.
  const format = (c, v) => (c.type === 'Currency' && v !== null && v !== undefined ? money(Number(v).toFixed(2)) : cell(v).replace(/^'(.*)'$/, '$1'));
  show(host, html`${nav}<div class="panel"><h2>${name}</h2>
    <p class="muted">${report.start} to ${report.end}, from the ERPNext ledger.</p>
    ${table(
      report.columns.map((c) => [
        c.label,
        (r) => html`<span class="indent-${String(Math.min(r.indent ?? 0, 5))}">${format(c, r[c.field])}</span>`,
        numeric(c) ? 'num' : '',
      ]),
      report.rows,
      'No entries in this period.',
    )}</div>`);
}
