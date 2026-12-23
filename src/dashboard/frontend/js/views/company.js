/* The company profile: what is said about the company, and how well it is supported. */

import { api, dateTime, money } from '../api.js';
import { ask, button, can, facts, html, panel, pill, reload, show, sourceLink, table, words } from '../ui.js';

const C = '/api/company';
const STAGES = ['idea', 'prototype', 'pilot', 'early_revenue', 'growth'];

const support = (s) => html`<div>${money(s.amount, s.currency)} from ${s.source}${s.programme ? `, ${s.programme}` : ''}
  <div class="muted">${[s.kind, s.purpose, s.received_on, s.disbursed === false ? 'not yet disbursed' : ''].filter(Boolean).join(' · ')}</div></div>`;

function shown(item, value = item.value) {
  if (value === null || value === undefined) return '';
  if (item.kind === 'yes_no') return value ? 'Yes' : 'No';
  if (item.kind === 'list') return value.join(', ');
  if (item.kind === 'money') return money(value, 'INR');
  if (item.kind === 'percent') return `${value}%`;
  if (item.kind === 'support') return value.length ? value.map(support) : 'None';
  return item.kind === 'stage' ? words(value) : String(value);
}

function valueField(item) {
  const base = { name: 'value', label: item.label, required: true, value: item.value };
  if (item.kind === 'yes_no') return { ...base, options: [['yes', 'Yes'], ['no', 'No']], value: item.value === null ? undefined : item.value ? 'yes' : 'no' };
  if (item.kind === 'stage') return { ...base, options: STAGES };
  if (item.kind === 'date') return { ...base, type: 'date' };
  if (item.kind === 'list') return { ...base, value: item.value?.join(', '), hint: 'Separated by commas.' };
  if (item.kind === 'trl') return { ...base, hint: '1 to 9. Use the level you can show evidence for.' };
  return base;
}

function edit(item) {
  const statuses = can('fundraising.approve') ? ['verified', 'unverified', 'assumption', 'plan'] : ['unverified', 'assumption', 'plan'];
  const rest = [
    { name: 'status', label: 'How sure', options: statuses, required: true, value: item.status ?? 'unverified', hint: 'Only "verified" and "unverified" count as true now. Assumptions and plans are never presented as facts.' },
    { name: 'evidence', label: 'Document or evidence', type: 'textarea', value: item.evidence },
    { name: 'source_url', label: 'Official page', type: 'url', value: item.source_url },
    { name: 'as_of', label: 'True as of', type: 'date', value: item.as_of },
  ];
  const put = ({ value, ...v }) => api.put(`${C}/profile/${item.key}`, { ...v, value }).then(reload);
  if (item.kind !== 'support') {
    ask(item.label, [valueField(item), ...rest], put);
    return;
  }
  ask('Add earlier support', [
    { name: 'source', label: 'Who gave it', required: true },
    { name: 'programme', label: 'Programme' },
    { name: 'kind', label: 'Kind', options: ['grant', 'subsidy', 'reimbursement', 'prize', 'loan', 'equity'] },
    { name: 'amount', label: 'Amount', required: true },
    { name: 'currency', label: 'Currency', value: 'INR' },
    { name: 'purpose', label: 'What it was for' },
    { name: 'received_on', label: 'Received on', type: 'date' },
    { name: 'disbursed', label: 'The money has been received', type: 'checkbox', value: true },
    ...rest.slice(0, 3),
  ], ({ status, evidence, source_url, ...one }) => put({ status, evidence, source_url, value: [...(item.value ?? []), one] }));
}

export async function renderCompany(host, [section, key] = []) {
  const { items } = await api.get(`${C}/profile`);
  const writer = can('fundraising.write');
  if (section === 'history' && key) {
    const item = items.find((i) => i.key === key);
    const { items: versions } = await api.get(`${C}/profile/${key}/history`);
    show(host, html`<h1>${item.label}</h1><p><a href="#/company">Back to the profile</a></p>${panel('Every version', table([
      ['Version', (v) => String(v.version)], ['Said', (v) => (v.value === null ? 'withdrawn' : shown(item, v.value))],
      ['How sure', (v) => pill(v.status)], ['Evidence', (v) => html`${v.evidence} ${sourceLink(v)}`],
      ['By', (v) => v.verified_by ?? v.recorded_by], ['When', (v) => dateTime(v.recorded_at)],
    ], versions))}`);
    return;
  }
  const groups = [...new Set(items.map((i) => i.group))];
  const recorded = items.filter((i) => i.value !== null);
  const by = Object.fromEntries(items.map((i) => [i.key, i]));
  show(host, html`<h1>Company profile</h1>
    <p class="hint">Grant eligibility, investor matching and drafts read from here. What is missing stays missing: nothing is guessed.</p>
    ${facts([['Recorded', `${recorded.length} of ${items.length}`], ['Verified', String(recorded.filter((i) => i.status === 'verified').length)]])}
    ${groups.map((g) => panel(g, table([
      ['', (i) => html`<strong>${i.label}</strong>`],
      ['', (i) => (i.value === null ? html`<span class="muted">not recorded</span>` : shown(i))],
      ['', (i) => pill(i.status)],
      ['', (i) => html`${i.evidence} ${sourceLink(i)}`],
      ['', (i) => html`<div class="inline-actions">${writer ? button('edit', i.kind === 'support' ? 'Add' : i.value === null ? 'Record' : 'Change', { key: i.key }) : ''}
        ${writer && i.kind === 'support' ? button('none', 'There was none', { key: i.key }) : ''}
        ${writer && i.version && i.value !== null ? button('withdraw', 'Withdraw', { key: i.key }) : ''}
        ${i.version ? html`<a href="#/company/history/${i.key}">history</a>` : ''}</div>`],
    ], items.filter((i) => i.group === g)), g === groups[0] && writer ? button('import', 'Import from a file') : ''))}`, {
    edit: ({ key: k }) => edit(by[k]),
    none: async ({ key: k }) => {
      await api.put(`${C}/profile/${k}`, { value: [], status: 'unverified' });
      reload();
    },
    withdraw: ({ key: k }) => ask(`Withdraw: ${by[k].label}`, [{ name: 'reason', label: 'Why', required: true }], async (v) => {
      await api.post(`${C}/profile/${k}/withdraw`, v);
      reload();
    }, 'Withdraw'),
    import: () => ask('Import statements', [{ name: 'file', label: 'A JSON file with a list named "facts"', type: 'file', required: true }], async ({ file }) => {
      let body;
      try {
        body = JSON.parse(await file.text());
      } catch {
        throw new Error('That file is not JSON');
      }
      await api.post(`${C}/profile-import`, { facts: body.facts });
      reload();
    }, 'Import'),
  });
}
