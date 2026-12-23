/* Grants: programmes found, and applications from checklist to money spent. */

import { api, money } from '../api.js';
import { toast } from '../app.js';
import { clearable } from '../outreach.js';
import { ask, button, can, facts, html, panel, people, pill, reload, show, sourceLink, subtabs, table, words } from '../ui.js';

const G = '/api/grants';
const today = () => new Date().toISOString().slice(0, 10);

export async function renderGrants(host, [tab = 'found', id] = []) {
  const nav = html`<h1>Grants</h1>${subtabs('grants', ['found', 'applications', 'sources'], tab)}`;
  if (tab === 'applications' && id) await renderApplication(host, nav, id);
  else if (tab === 'applications') await renderApplications(host, nav);
  else if (tab === 'sources') await renderSources(host, nav);
  else if (id && /^\d+$/.test(id)) await renderProgramme(host, nav, id);
  else await renderFound(host, nav, id);
}

const range = (g) => {
  if (!g.funding_max && !g.funding_min) return '';
  const top = money(g.funding_max ?? g.funding_min, g.currency ?? '');
  return g.funding_min && g.funding_max && g.funding_min !== g.funding_max ? `${money(g.funding_min, g.currency ?? '')} to ${top}` : top;
};
const closes = (g) => html`${g.is_rolling ? 'rolling' : g.deadline ?? 'not found'} ${pill(g.assessment.urgency)}`;
const ORDERS = { relevance: 'Most relevant', closing: 'Closing soonest', newest: 'Newest' };

async function start(id) {
  const made = await api.post(`${G}/applications`, { opportunity_id: id });
  window.location.hash = `#/grants/applications/${made.id}`;
}

const pdf = () => ask('Read PDF guidelines', [
  { name: 'name', label: 'Programme', required: true },
  { name: 'source_url', label: 'Where the PDF is published', type: 'url', required: true },
  { name: 'country', label: 'Funder\'s country', value: 'India' },
  { name: 'file', label: 'The PDF', type: 'file', required: true },
], async ({ file, ...v }) => {
  const made = await api.upload(`${G}/found/pdf`, file, v);
  window.location.hash = `#/grants/found/${made.id}`;
}, 'Read');

async function renderFound(host, nav, order = 'relevance') {
  const { items, total } = await api.get(`${G}/found`, { limit: 200, order: ORDERS[order] ? order : 'relevance' });
  const writer = can('fundraising.write');
  show(host, html`${nav}
    <nav class="subtabs">${Object.entries(ORDERS).map(([k, label]) => html`<a href="#/grants/found/${k}" class="${k === order ? 'active' : ''}">${label}</a>`)}</nav>
    ${panel(`Programmes (${total})`, table([
    ['Programme', (g) => html`<a href="#/grants/found/${String(g.id)}">${g.name}</a> ${sourceLink(g)}
      <div class="muted">${[g.detail?.funder, g.country].filter(Boolean).join(' · ')}</div>`],
    ['Amount', range, 'num'],
    ['Closes', closes],
    ['May we apply?', (g) => html`${pill(g.eligibility.outcome)}<div class="muted">${g.eligibility.summary}</div>`],
    ['Relevance', (g) => `${g.assessment.score}/100`, 'num'],
    ['Checked', (g) => g.detail?.last_verified_on ?? pill('unverified')],
    ['', (g) => writer && html`<div class="inline-actions">${button('start', 'Apply', { id: g.id }, 'small primary')}${button('dismiss', 'Dismiss', { id: g.id })}</div>`],
  ], items, 'Nothing found yet. The search runs weekly, or read a page now.'), writer ? html`<div class="inline-actions">${button('read', 'Read a page')}${button('pdf', 'Read a PDF')}</div>` : '')}
    <p class="hint">This covers the listed sources and what people added, not every programme there is. Relevance and
      eligibility are separate: a relevant programme may still be closed to us.</p>`, {
    pdf,
    read: () => ask('Read a funder\'s page', [
      { name: 'name', label: 'Programme', required: true },
      { name: 'source_url', label: 'Official page', type: 'url', required: true },
      { name: 'country', label: 'Funder\'s country', value: 'India' },
      { name: 'text', label: 'Paste the page\'s text', type: 'textarea', required: true },
    ], async (v) => {
      await api.post(`${G}/found`, v);
      reload();
    }, 'Read'),
    start: ({ id }) => start(id),
    dismiss: async ({ id }) => {
      await api.post(`${G}/found/${id}/dismiss`);
      reload();
    },
  });
}

const RULES = {
  country: ['Incorporated in one of', 'Countries, separated by commas'], state: ['Based in one of', 'States, separated by commas'],
  max_age_years: ['Company no older than', 'Years'], min_age_years: ['Company at least this old', 'Years'],
  dpiit: ['DPIIT recognised'], msme: ['Udyam (MSME) registered'], incubated: ['Incubated'],
  sector: ['Works in one of', 'Sectors, separated by commas'], stage: ['At one of these stages', 'idea, prototype, pilot, early_revenue, growth'],
  min_trl: ['TRL at least', '1 to 9'], max_trl: ['TRL at most', '1 to 9'],
  max_revenue: ['Revenue at most', 'INR'], min_revenue: ['Revenue at least', 'INR'],
  indian_ownership: ['Indian shareholding at least', 'Percent'], max_prior_support: ['Earlier public support at most', 'INR'],
  not_already_supported: ['Not already supported by', 'Programmes or funders, separated by commas'],
  partner: ['Needs a partner'], other: ['Another condition'],
};
const ruleValue = (r) => (Array.isArray(r.value) ? r.value.map(words).join(', ') : r.value ?? '');

async function renderProgramme(host, nav, id) {
  const url = `${G}/found/${id}`;
  const g = await api.get(url);
  const d = g.detail ?? {};
  const writer = can('fundraising.write');
  const act = async (promise) => {
    await promise;
    reload();
  };
  const e = g.eligibility;
  const rows = g.rules.map((r, i) => ({ ...r, check: e.checks[i] }));
  const person = (kind) => ['partner', 'other'].includes(kind);
  show(host, html`${nav}
    ${panel(html`${g.name} ${pill(d.status)}`, html`${facts([
      ['Funder', d.funder], ['Funder\'s country', g.country], ['Who it covers', d.jurisdiction], ['Kind', words(d.funding_kind)],
      ['Amount', range(g)], ['Matching contribution', d.matching], ['Opens', g.opens_on], ['Closes', closes(g)],
      ['Page read', sourceLink(g)], ['Apply at', sourceLink({ source_url: d.apply_url })], ['Guidelines', sourceLink({ source_url: d.guidelines_url })],
      ['Pays for', d.eligible_expenses], ['Does not pay for', d.excluded_expenses], ['Documents needed', d.required_documents], ['Contact', d.contact],
      ['Last checked', d.last_verified_on ? `${d.last_verified_on} by ${d.verified_by}` : pill('unverified')], ['How it was checked', d.evidence],
    ])}`, writer ? html`<div class="inline-actions">${button('edit', 'Edit')}${button('verify', 'I checked this today')}${button('start', 'Apply', { id: g.id }, 'small primary')}</div>` : '')}
    ${panel(html`May we apply? ${pill(e.outcome)}`, html`<p>${e.summary}</p>
      ${e.disclosures.length ? html`<h3>Earlier support to disclose</h3><ul>${e.disclosures.map((x) => html`<li>${x}</li>`)}</ul>` : ''}
      ${table([
        ['Condition', (r) => html`${RULES[r.kind][0]} <strong>${ruleValue(r)}</strong>${r.is_mandatory ? '' : html` <span class="muted">(optional)</span>`}
          <div class="muted">${r.quote ? `“${r.quote}”` : ''} ${sourceLink(r)}</div>`],
        ['Us', (r) => html`${pill(r.check.finding)}<div class="muted">${r.check.reason}</div>`],
        ['Our statement', (r) => (r.check.fact ? html`<a href="#/company">${words(r.check.fact)}</a> ${pill(r.check.fact_verified ? 'verified' : 'unverified')}` : r.ruling_evidence)],
        ['Compared with the page', (r) => (r.confirmed_on ? `${r.confirmed_on} by ${r.confirmed_by}` : pill('unverified'))],
        ['', (r) => writer && html`<div class="inline-actions">${r.confirmed_on ? '' : button('confirm', 'Confirm', { id: r.id })}
          ${person(r.kind) ? button('ruling', 'Decide', { id: r.id }) : ''}${button('drop', 'Remove', { id: r.id })}</div>`],
      ], rows, 'No condition recorded yet. Add them from the funder\'s page.')}`, writer ? button('rule', 'Add condition') : '')}
    ${panel('Relevance', html`<p>${`${g.assessment.score}/100`}</p><ul>${[...g.assessment.blockers, ...g.assessment.warnings].map((w) => html`<li>${w}</li>`)}</ul>`)}`, {
    start: ({ id: n }) => start(n),
    edit: () => ask('Edit programme', clearable([
      { name: 'name', label: 'Programme', required: true, value: g.name },
      { name: 'funder', label: 'Funder', value: d.funder },
      { name: 'jurisdiction', label: 'Who it covers', value: d.jurisdiction, hint: 'For example: companies registered in India.' },
      { name: 'funding_kind', label: 'Kind of money', required: true, value: d.funding_kind ?? 'unknown', options: ['grant', 'equity', 'debt', 'reimbursement', 'subsidy', 'prize', 'mixed', 'unknown'] },
      { name: 'status', label: 'Now', required: true, value: d.status ?? 'unknown', options: ['open', 'forthcoming', 'closed', 'unknown'] },
      { name: 'currency', label: 'Currency', required: true, value: g.currency },
      { name: 'amount_min', label: 'Smallest amount', value: d.amount_min }, { name: 'amount_max', label: 'Largest amount', value: d.amount_max },
      { name: 'matching', label: 'What we must put in', value: d.matching },
      { name: 'opens_on', label: 'Opens', type: 'date', value: g.opens_on }, { name: 'closes_on', label: 'Closes', type: 'date', value: g.deadline },
      { name: 'is_rolling', label: 'Open all year', type: 'checkbox', value: g.is_rolling },
      { name: 'eligible_expenses', label: 'Pays for', type: 'textarea', value: d.eligible_expenses },
      { name: 'excluded_expenses', label: 'Does not pay for', type: 'textarea', value: d.excluded_expenses },
      { name: 'required_documents', label: 'Documents needed', type: 'textarea', value: d.required_documents },
      { name: 'apply_url', label: 'Apply at', type: 'url', value: d.apply_url }, { name: 'guidelines_url', label: 'Guidelines', type: 'url', value: d.guidelines_url },
      { name: 'contact', label: 'Contact', value: d.contact },
    ]), (v) => act(api.patch(url, v))),
    verify: () => ask('Checked against the official page', [{ name: 'evidence', label: 'What you compared', type: 'textarea', required: true, hint: 'For example: the amount, dates and conditions on the call page.' }],
      (v) => act(api.post(`${url}/verify`, v)), 'Record'),
    rule: () => ask('Add condition', [
      { name: 'kind', label: 'Condition', required: true, options: Object.entries(RULES).map(([k, [label]]) => [k, label]) },
      { name: 'value', label: 'Value', hint: 'Countries, years, INR or a TRL, depending on the condition. Leave empty for yes or no conditions.' },
      { name: 'quote', label: 'The funder\'s words', type: 'textarea', required: true },
      { name: 'is_mandatory', label: 'Every applicant must meet it', type: 'checkbox', value: true },
    ], (v) => act(api.post(`${url}/rules`, v)), 'Add'),
    confirm: ({ id: n }) => {
      const r = rows.find((x) => x.id === n);
      ask('Compare with the funder\'s page', [
        ...(RULES[r.kind][1] ? [{ name: 'value', label: RULES[r.kind][0], hint: RULES[r.kind][1], required: true, value: Array.isArray(r.value) ? r.value.join(', ') : r.value }] : []),
      ], (v) => act(api.post(`${url}/rules/${n}/confirm`, v)), 'It says this');
    },
    ruling: ({ id: n }) => ask('Do we meet it?', [
      { name: 'answer', label: 'Answer', required: true, options: [['yes', 'Yes, we meet it'], ['no', 'No']] },
      { name: 'evidence', label: 'How we know', type: 'textarea', required: true },
    ], (v) => act(api.post(`${url}/rules/${n}/ruling`, { is_met: v.answer === 'yes', evidence: v.evidence }))),
    drop: ({ id: n }) => ask('Remove condition', [{ name: 'reason', label: 'Why', required: true }], (v) => act(api.post(`${url}/rules/${n}/remove`, v)), 'Remove'),
  });
}

async function renderSources(host, nav) {
  const { items } = await api.get(`${G}/sources`);
  const writer = can('fundraising.write');
  show(host, html`${nav}${panel(`Where programmes are looked for (${items.length})`, table([
    ['Source', (s) => html`${s.name} ${sourceLink({ source_url: s.url })}<div class="muted">${words(s.country)} · ${s.kind}</div>`],
    ['Last read', (s) => s.last_read_at?.slice(0, 10)], ['Result', (s) => s.last_result],
    ['', (s) => (s.is_enabled ? 'on' : pill('paused'))],
    ['', (s) => writer && html`<div class="inline-actions">${button('read', 'Read now', { id: s.id })}${button('toggle', s.is_enabled ? 'Turn off' : 'Turn on', { id: s.id, on: !s.is_enabled })}</div>`],
  ], items), writer ? button('add', 'Add source', {}, 'primary') : '')}
    <p class="hint">Read weekly, a few pages at a time, and only where the site's robots.txt allows it. Being listed here does
      not mean Indian companies may apply; that is a condition on each programme.</p>`, {
    add: () => ask('Add source', [
      { name: 'name', label: 'Name', required: true }, { name: 'url', label: 'Address', type: 'url', required: true },
      { name: 'kind', label: 'Kind', required: true, value: 'site', options: [['site', 'A page that lists programmes'], ['feed', 'An RSS or Atom feed']] },
      { name: 'country', label: 'Funder\'s country', required: true, value: 'India' },
    ], async (v) => {
      await api.post(`${G}/sources`, v);
      reload();
    }),
    toggle: async ({ id, on }) => {
      await api.patch(`${G}/sources/${id}`, { is_enabled: on });
      reload();
    },
    read: async ({ id }) => {
      const r = await api.post(`${G}/sources/${id}/read`);
      toast(r.source.last_result, r.failed ? 'bad' : 'ok');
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
