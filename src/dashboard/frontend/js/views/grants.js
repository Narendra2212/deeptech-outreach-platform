/* Grants: programmes found, and applications from checklist to money spent. */

import { api, money } from '../api.js';
import { toast } from '../app.js';
import { clearable } from '../outreach.js';
import { ask, button, can, facts, html, panel, people, pill, reload, show, sourceLink, subtabs, table } from '../ui.js';

const G = '/api/grants';
const today = () => new Date().toISOString().slice(0, 10);

export async function renderGrants(host, [tab = 'found', id] = []) {
  const nav = html`<h1>Grants</h1>${subtabs('grants', ['found', 'applications'], tab)}`;
  if (tab === 'applications' && id) await renderApplication(host, nav, id);
  else if (tab === 'applications') await renderApplications(host, nav);
  else await renderFound(host, nav);
}

const range = (g) => {
  if (!g.funding_max && !g.funding_min) return '';
  const top = money(g.funding_max ?? g.funding_min, g.currency ?? '');
  return g.funding_min && g.funding_max && g.funding_min !== g.funding_max ? `${money(g.funding_min, g.currency ?? '')} to ${top}` : top;
};

async function renderFound(host, nav) {
  const { items, total } = await api.get(`${G}/found`, { limit: 200 });
  const writer = can('fundraising.write');
  show(host, html`${nav}${panel(`Programmes found (${total})`, table([
    ['Programme', (g) => html`<strong>${g.name}</strong> ${sourceLink(g)}<div class="muted">${g.country}</div>`],
    ['Amount', range, 'num'],
    ['Closes', (g) => html`${g.is_rolling ? 'rolling' : g.deadline ?? 'not found'} ${pill(g.assessment.urgency)}`],
    ['Fit', (g) => html`${String(g.assessment.score)} ${g.assessment.is_eligible ? '' : pill('blocked')}
      ${[...g.assessment.blockers, ...g.assessment.warnings].map((w) => html`<div class="muted">${w}</div>`)}`],
    ['', (g) => writer && html`<div class="inline-actions">${button('start', 'Apply', { id: g.id }, 'small primary')}${button('dismiss', 'Dismiss', { id: g.id })}</div>`],
  ], items, 'Nothing found yet. The search runs weekly, or read a page now.'), writer ? button('read', 'Read a page') : '')}
    <p class="hint">Read automatically from funders' pages, so check the amount, the dates and the conditions on the
      official page before relying on them.</p>`, {
    read: () => ask('Read a funder\'s page', [
      { name: 'name', label: 'Programme', required: true },
      { name: 'source_url', label: 'Official page', type: 'url', required: true },
      { name: 'country', label: 'Country', value: 'India' },
      { name: 'text', label: 'Paste the page\'s text', type: 'textarea', required: true },
    ], async (v) => {
      await api.post(`${G}/found`, v);
      reload();
    }, 'Read'),
    start: async ({ id }) => {
      const made = await api.post(`${G}/applications`, { opportunity_id: id });
      window.location.hash = `#/grants/applications/${made.id}`;
    },
    dismiss: async ({ id }) => {
      await api.post(`${G}/found/${id}/dismiss`);
      reload();
    },
  });
}

const fields = (owners, a = {}) => [
  { name: 'programme', label: 'Programme', required: true, value: a.programme },
  { name: 'funder', label: 'Funder', required: true, value: a.funder },
  { name: 'source_url', label: 'Official page', type: 'url', required: true, value: a.source_url },
  { name: 'last_verified_on', label: 'Rules last checked on that page', type: 'date', value: a.last_verified_on },
  { name: 'closes_on', label: 'Closes on', type: 'date', value: a.closes_on },
  { name: 'amount_requested', label: 'Amount requested', value: a.amount_requested },
  { name: 'owner_id', label: 'Looked after by', options: owners, whole: true, value: a.owner_id },
  { name: 'project', label: 'ERPNext project it funds', value: a.project },
];

async function renderApplications(host, nav) {
  const [{ items }, { states }, owners] = await Promise.all([api.get(`${G}/applications`), api.get(`${G}/summary`), people()]);
  show(host, html`${nav}
    ${states.length ? panel('Pipeline', table([
      ['State', (s) => pill(s.state)], ['Count', (s) => String(s.count), 'num'],
      ['Requested', (s) => money(s.requested, s.currency), 'num'], ['Awarded', (s) => money(s.awarded, s.currency), 'num'],
    ], states)) : ''}
    ${panel('Applications', table([
      ['Programme', (a) => html`<a href="#/grants/applications/${String(a.id)}">${a.programme}</a><div class="muted">${a.funder}</div>`],
      ['State', (a) => pill(a.state)], ['Closes', (a) => a.closes_on],
      ['Conditions met', (a) => `${a.met} of ${a.conditions}`],
      ['Requested', (a) => a.amount_requested && money(a.amount_requested, a.currency), 'num'],
    ], items, 'No applications yet. Start one from a programme found, or add it here.'),
    can('fundraising.write') ? button('add', 'Add application', {}, 'primary') : '')}`, {
    add: () => ask('Add application', fields(owners), async (v) => {
      const made = await api.post(`${G}/applications`, v);
      window.location.hash = `#/grants/applications/${made.id}`;
    }),
  });
}

async function renderApplication(host, nav, id) {
  const url = `${G}/applications/${id}`;
  const [a, owners] = await Promise.all([api.get(url), people()]);
  const writer = can('fundraising.write');
  const draft = writer && a.state === 'preparing';
  const awarded = writer && a.state === 'awarded';
  const send = async (method, path, body, done) => {
    await api[method](`${url}${path}`, body);
    if (done) toast(done);
    reload();
  };
  const form = (title, list, method, path) => ask(title, list, (v) => send(method, path, v));
  const cash = (v) => v && money(v, a.currency);

  const actions = html`<div class="inline-actions">
    ${writer ? button(a.state === 'preparing' ? 'edit' : 'owner', 'Edit') : ''}
    ${draft ? button('approval', 'Request approval', {}, 'small primary') : ''}
    ${writer && a.state === 'pending_approval' ? html`${button('reopen', 'Change it')}${button('submitted', 'Record submission', {}, 'small primary')}` : ''}
    ${writer && a.state === 'submitted' ? button('question', 'Funder asked something') : ''}
    ${writer && a.state === 'clarification' ? button('answer', 'We answered', {}, 'small primary') : ''}
    ${writer && ['submitted', 'clarification'].includes(a.state) ? button('outcome', 'Record outcome', {}, 'small primary') : ''}
    ${draft || (writer && a.state === 'pending_approval') ? button('withdraw', 'Withdraw') : ''}
    ${awarded ? button('close', 'Close') : ''}</div>`;

  const u = a.utilisation;
  show(host, html`${nav}
    ${panel(html`${a.programme} ${pill(a.state)}`, html`${facts([
      ['Funder', a.funder], ['Official page', sourceLink(a)], ['Rules last checked', a.last_verified_on], ['Closes', a.closes_on],
      ['Requested', cash(a.amount_requested)], ['Awarded', cash(a.amount_awarded)], ['Agreement', a.agreement],
      ['Submitted', a.submitted_on], ['Reference', a.reference], ['Acknowledgement', a.acknowledgement],
      ['Looked after by', Object.fromEntries(owners)[a.owner_id]], ['ERPNext project', a.project], ['Outcome', a.outcome_note],
    ])}${a.gaps.length ? html`<h3>Before it can be approved</h3><ul class="gaps">${a.gaps.map((g) => html`<li>${g}</li>`)}</ul>` : ''}
    ${a.state === 'pending_approval' ? html`<p class="muted">Once approved, a person submits it on the funder's portal and records the acknowledgement here.</p>` : ''}`, actions)}
    ${panel('Conditions', table([
      ['Condition', (r) => html`${r.text}${r.is_mandatory ? '' : html`<div class="muted">optional</div>`}`],
      ['How it is met', (r) => (r.evidence ? html`${r.evidence}<div class="muted">${r.met_by}</div>` : pill('not shown'))],
      ['', (r) => draft && html`<div class="inline-actions">${button('meet', r.evidence ? 'Change' : 'Show', { id: r.id })}${button('drop', 'Remove', { id: r.id })}</div>`],
    ], a.checklist, 'List the funder\'s conditions, in their words.'), draft ? button('condition', 'Add condition') : '')}
    ${panel('Budget', html`${table([
      ['Category', (b) => b.category], ['Budget', (b) => cash(b.budget), 'num'], ['Spent', (b) => cash(b.spent), 'num'], ['Left', (b) => cash(b.left), 'num'],
    ], u.lines, 'No budget yet.')}${a.amount_awarded ? facts([['Received', cash(u.received)], ['Spent', cash(u.spent)], ['Received and not spent', cash(u.unspent_of_received)]]) : ''}`,
    html`<div class="inline-actions">${draft ? button('budget', 'Set budget') : ''}${awarded ? button('expense', 'Record spending') : ''}</div>`)}
    ${a.amount_awarded ? panel('Milestones and instalments', table([
      ['Milestone', (m) => m.title], ['Due', (m) => m.due_on],
      ['Completed', (m) => m.completed_on && html`${m.completed_on}<div class="muted">${m.completion_evidence}</div>`],
      ['Instalment', (m) => cash(m.amount), 'num'],
      ['Received', (m) => m.received_on && html`${cash(m.received_amount)}<div class="muted">${m.received_on}, ${m.bank_reference}</div>`, 'num'],
      ['', (m) => awarded && html`<div class="inline-actions">${m.completed_on ? '' : button('complete', 'Complete', { id: m.id })}
        ${m.received_on ? '' : button('received', 'Money received', { id: m.id })}</div>`],
    ], a.milestones, 'None yet.'), awarded ? button('milestone', 'Add milestone') : '') : ''}
    ${a.expenses.length ? panel('Spending', table([
      ['Date', (e) => e.spent_on], ['Document', (e) => e.document], ['Category', (e) => u.lines.find((l) => l.id === e.budget_line_id)?.category],
      ['Amount', (e) => cash(e.amount), 'num'], ['Recorded by', (e) => e.recorded_by],
    ], a.expenses)) : ''}
    ${panel('Application text', a.draft ? html`<pre class="output">${a.draft}</pre>` : html`<p class="empty">Not written yet.</p>`,
    draft ? html`<div class="inline-actions">${a.draft ? '' : button('prepare', 'Prepare a first draft')}${button('write', 'Edit')}</div>` : '')}`, {
    edit: () => form('Edit application', clearable(fields(owners, a)), 'patch', ''),
    owner: () => form('Edit application', clearable(fields(owners, a).filter((f) => ['owner_id', 'project'].includes(f.name))), 'patch', ''),
    condition: () => form('Add condition', [
      { name: 'text', label: 'In the funder\'s words', type: 'textarea', required: true },
      { name: 'is_mandatory', label: 'Mandatory', type: 'checkbox', value: true },
    ], 'post', '/requirements'),
    meet: ({ id: rid }) => {
      const r = a.checklist.find((x) => x.id === rid);
      form(r.text, [{ name: 'evidence', label: 'How we meet it, and where the proof is', type: 'textarea', value: r.evidence, clear: true }], 'put', `/requirements/${rid}`);
    },
    drop: ({ id: rid }) => send('del', `/requirements/${rid}`),
    budget: () => ask('Budget', [{
      name: 'lines', label: 'One line for each category: name, then the amount', type: 'textarea', required: true,
      value: a.budget.map((b) => `${b.category} ${b.amount}`).join('\n'), hint: 'For example: Prototype parts 1500000',
    }], (v) => send('put', '/budget', { lines: v.lines.split('\n').filter((l) => l.trim()).map((line) => {
      const match = /^(.*\S)\s+([\d,.]+)\s*$/.exec(line);
      if (!match) throw new Error(`"${line.trim()}" needs a name and an amount`);
      return { category: match[1], amount: match[2].replaceAll(',', '') };
    }) })),
    prepare: () => send('post', '/draft'),
    write: () => form('Application text', [{ name: 'draft', label: 'Text', type: 'textarea', value: a.draft, clear: true }], 'patch', ''),
    approval: () => send('post', '/request-approval', undefined, 'Sent for approval'),
    reopen: () => send('post', '/reopen'),
    submitted: () => form('Record submission', [
      { name: 'submitted_on', label: 'Submitted on', type: 'date', required: true, value: today() },
      { name: 'reference', label: 'Application number', required: true },
      { name: 'acknowledgement', label: 'Acknowledgement, and where it is filed', type: 'textarea', required: true },
    ], 'post', '/submission'),
    question: () => form('What the funder asked', [
      { name: 'question', label: 'Question', type: 'textarea', required: true }, { name: 'answer_by', label: 'Answer by', type: 'date' },
    ], 'post', '/questions'),
    answer: () => form('What we answered', [{ name: 'answer', label: 'Answer', type: 'textarea', required: true }], 'post', '/answers'),
    outcome: () => form('Outcome', [
      { name: 'outcome', label: 'Outcome', required: true, options: ['awarded', 'rejected', 'withdrawn'] },
      { name: 'note', label: 'What the funder said', type: 'textarea', required: true },
      { name: 'amount_awarded', label: 'Amount awarded' }, { name: 'agreement', label: 'Where the agreement is filed' },
    ], 'post', '/outcome'),
    withdraw: () => ask('Withdraw this application', [{ name: 'note', label: 'Reason', required: true }],
      (v) => send('post', '/outcome', { ...v, outcome: 'withdrawn' })),
    close: () => form('Close this grant', [{ name: 'note', label: 'How the funder accepted the final report', required: true }], 'post', '/close'),
    milestone: () => form('Add milestone', [
      { name: 'title', label: 'Milestone or report', required: true }, { name: 'due_on', label: 'Due on', type: 'date', required: true },
      { name: 'amount', label: 'Instalment paid for it' },
    ], 'post', '/milestones'),
    complete: ({ id: mid }) => form('Complete milestone', [
      { name: 'evidence', label: 'Evidence', type: 'textarea', required: true },
      { name: 'completed_on', label: 'Completed on', type: 'date', required: true, value: today() },
    ], 'post', `/milestones/${mid}/complete`),
    received: ({ id: mid }) => form('Money received', [
      { name: 'amount', label: 'Amount', required: true, value: a.milestones.find((m) => m.id === mid).amount },
      { name: 'received_on', label: 'Date', type: 'date', required: true, value: today() },
      { name: 'bank_reference', label: 'Bank reference', required: true, hint: 'The ledger entry itself is made in ERPNext.' },
    ], 'post', `/milestones/${mid}/received`),
    expense: () => form('Record spending', [
      { name: 'budget_line_id', label: 'Category', required: true, whole: true, options: u.lines.map((l) => [l.id, `${l.category} (${l.left} left)`]) },
      { name: 'amount', label: 'Amount', required: true }, { name: 'spent_on', label: 'Date', type: 'date', required: true, value: today() },
      { name: 'document', label: 'Purchase invoice number', required: true, hint: 'Each invoice can be charged once.' },
    ], 'post', '/expenses'),
  });
}
