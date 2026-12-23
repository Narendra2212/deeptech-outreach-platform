/* Compliance: what the company must do, by when, who checks it, and the proof. */

import { api, dateTime } from '../api.js';
import { state, toast } from '../app.js';
import {
  ask, button, can, download, facts, html, pill, reload, show, sourceLink, subtabs, table, words,
} from '../ui.js';

const C = '/api/compliance';
const CATEGORIES = ['corporate', 'tax', 'employment', 'contract', 'intellectual_property', 'licence', 'insurance', 'recognition', 'drone', 'other'];
const PROFESSIONS = ['chartered_accountant', 'company_secretary', 'lawyer', 'regulatory_consultant'];

export async function renderCompliance(host, [tab = 'register', id] = []) {
  const nav = html`<h1>Compliance</h1>${subtabs('compliance', ['register', 'calendar'], tab === 'calendar' ? tab : 'register')}`;
  if (tab === 'items' && id) await renderItem(host, nav, id);
  else if (tab === 'calendar') await renderCalendar(host, nav);
  else await renderRegister(host, nav);
}

const panel = (title, body, action = '') =>
  html`<div class="panel"><div class="panel-head"><h2>${title}</h2>${action}</div>${body}</div>`;

const itemFields = (people, v = {}) => [
  { name: 'requirement', label: 'Requirement', required: true, value: v.requirement },
  { name: 'category', label: 'Category', required: true, options: CATEGORIES, value: v.category },
  { name: 'jurisdiction', label: 'Jurisdiction', required: true, value: v.jurisdiction ?? 'India' },
  { name: 'authority', label: 'Authority', value: v.authority },
  { name: 'rule', label: 'Specific rule', type: 'textarea', value: v.rule, hint: 'The act, section or notification, as your adviser gives it.' },
  { name: 'source_url', label: 'Official source', type: 'url', value: v.source_url },
  { name: 'last_verified_on', label: 'Rule last checked', type: 'date', value: v.last_verified_on },
  { name: 'details', label: 'Details', type: 'textarea', value: v.details },
  { name: 'owner_id', label: 'Responsible person', whole: true, value: v.owner_id, options: people.owners.map((p) => [p.id, p.full_name]) },
  { name: 'reviewer_id', label: 'Reviewer', whole: true, value: v.reviewer_id, options: people.reviewers.map((p) => [p.id, p.full_name]), hint: 'Leave empty if the professional has no account here.' },
  { name: 'profession', label: 'Kind of professional', value: v.profession, options: PROFESSIONS },
  { name: 'next_action', label: 'Next action', type: 'textarea', value: v.next_action },
  { name: 'recurs_every_months', label: 'Repeats every (months)', type: 'number', whole: true, value: v.recurs_every_months, hint: 'Leave empty if it does not repeat. 1 monthly, 3 quarterly, 12 yearly.' },
  { name: 'notice_days', label: 'Remind this many days before', type: 'number', whole: true, required: true, value: v.notice_days ?? 30 },
  { name: 'renews_on', label: 'Renewal or expiry date', type: 'date', value: v.renews_on, hint: 'For certificates, policies and registrations.' },
];

const flags = (item) => html`${item.attention.map((a) => html`${pill(a)} `)}`;

async function renderRegister(host, nav) {
  const [{ items, total }, people] = await Promise.all([api.get(`${C}/items`), api.get(`${C}/people`)]);
  const writer = can('compliance.write');
  show(host, html`${nav}
    <p class="muted">This register records what people and professionals decide. It does not give legal or tax advice, and it submits nothing.</p>
    ${panel(`Register (${total})`, table([
      ['Requirement', (i) => html`<a href="#/compliance/items/${String(i.id)}">${i.requirement}</a><div class="muted">${words(i.category)}${i.authority ? `, ${i.authority}` : ''}</div>`],
      ['Applies', (i) => pill(i.applicability)],
      ['Next due', (i) => i.next_filing && html`<span class="nowrap">${i.next_filing.due_on}</span><div class="muted">${words(i.next_filing.state)}</div>`],
      ['Renewal', (i) => i.renews_on && html`<span class="nowrap">${i.renews_on}</span>`],
      ['Responsible', (i) => i.owner],
      ['Attention', flags],
    ], items, writer ? 'Nothing yet. Start from the list of common subjects, or add your own.' : 'Nothing is waiting for you.'),
    writer ? html`<div class="inline-actions">${button('starter', 'Add common subjects')}${button('add', 'Add item', {}, 'primary')}</div>` : '')}`, {
    add: () => ask('Add item', itemFields(people), async (v) => {
      const item = await api.post(`${C}/items`, v);
      window.location.hash = `#/compliance/items/${item.id}`;
    }),
    starter: async () => {
      const { added } = await api.post(`${C}/starter`);
      toast(added ? `${added} subjects added. Assess each one.` : 'They are all on the register already');
      reload();
    },
  });
}

async function renderCalendar(host, nav) {
  const { items } = await api.get(`${C}/calendar`);
  const months = Map.groupBy(items, (e) => e.on.slice(0, 7));
  show(host, html`${nav}${items.length ? [...months].map(([month, entries]) => panel(month, table([
    ['Date', (e) => html`${e.on}${e.confirmed ? '' : html`<div class="muted">to confirm</div>`}`],
    ['Requirement', (e) => html`<a href="#/compliance/items/${String(e.item_id)}">${e.requirement}</a>${e.period ? html`<div class="muted">${e.period}</div>` : ''}`],
    ['Type', (e) => (e.kind === 'renewal' ? 'renewal' : words(e.category))],
    ['State', (e) => pill(e.state)],
    ['Responsible', (e) => e.owner],
  ], entries))) : html`<p class="empty">No dates in the next year.</p>`}`);
}

async function renderItem(host, nav, id) {
  const [item, people] = await Promise.all([api.get(`${C}/items/${id}`), api.get(`${C}/people`)]);
  const writer = can('compliance.write');
  const reviewer = can('compliance.approve');
  const filing = (fid) => item.filings.find((f) => f.id === fid);
  const send = async (path, body, done) => {
    await api.post(`${C}${path}`, body);
    if (done) toast(done);
    reload();
  };
  // Someone recording an outside opinion must say whose it is.
  const reviewFields = [
    { name: 'answer', label: 'Answer', required: true, options: [['yes', 'I agree'], ['no', 'Send back']] },
    { name: 'note', label: 'Reasons', type: 'textarea', required: true },
    ...(item.reviewer_id === state.me.user_id ? [] : [{
      name: 'professional', label: 'Professional and membership number', required: true,
      hint: 'You are recording a written opinion from someone outside. File the letter as evidence first.',
    }]),
  ];
  const giveReview = (title, path) => ask(title, reviewFields, ({ answer, ...v }) =>
    send(path, { ...v, agree: answer === 'yes' }));

  const steps = (f) => html`<div class="inline-actions">
    ${writer && f.state !== 'completed' ? button('date', f.due_confirmed ? 'Change date' : 'Confirm date', { id: f.id }, f.due_confirmed ? 'small' : 'small primary') : ''}
    ${writer && f.state === 'open' && f.due_confirmed ? button('prepare', 'Hand over', { id: f.id }, 'small primary') : ''}
    ${reviewer && f.state === 'prepared' ? button('review', 'Review', { id: f.id }, 'small primary') : ''}
    ${writer && (f.state === 'reviewed' || (f.state === 'prepared' && !item.needs_review)) ? button('complete', 'Record submission', { id: f.id }, 'small primary') : ''}
    ${button('pack', 'Handoff pack', { id: f.id })}</div>`;

  const history = (f) => html`${f.preparation_note ? html`<div>Prepared by ${f.prepared_by}: ${f.preparation_note}</div>` : ''}
    ${f.review_note ? html`<div>Review${f.reviewed_by ? ` by ${f.reviewed_by}` : ', sent back'}: ${f.review_note}</div>` : ''}
    ${f.reference ? html`<div>Submitted ${f.submitted_on}, reference ${f.reference}</div>` : ''}`;

  show(host, html`${nav}
    ${panel(item.requirement, html`<p>${flags(item)}</p>${facts([
      ['Category', words(item.category)], ['Jurisdiction', item.jurisdiction], ['Authority', item.authority],
      ['Specific rule', item.rule], ['Official source', sourceLink(item)], ['Rule last checked', item.last_verified_on],
      ['Responsible', item.owner], ['Reviewer', item.reviewer ?? words(item.profession)], ['Renewal', item.renews_on],
      ['Repeats', item.recurs_every_months && (item.recurs_every_months === 1 ? 'every month' : `every ${item.recurs_every_months} months`)],
      ['Next action', item.next_action], ['Details', item.details],
    ])}`, writer ? button('edit', 'Edit') : '')}
    ${panel(html`Does it apply? ${pill(item.applicability)}`, html`${facts([
      ['Reason', item.applicability_reason], ['Assessed by', item.assessed_by],
      ['Professional review', item.applicability_review],
      ['Reviewed by', item.applicability_reviewed_by && `${item.applicability_reviewed_by}, ${dateTime(item.applicability_reviewed_at)}`],
    ])}`, html`<div class="inline-actions">${button('question', 'Handoff pack')}${writer ? button('assess', 'Assess') : ''}
      ${reviewer && item.applicability !== 'undetermined' && !item.applicability_reviewed_at ? button('reviewAssessment', 'Review', {}, 'small primary') : ''}</div>`)}
    ${panel('Dates', table([
      ['Due', (f) => html`${f.due_on}${f.due_confirmed ? '' : html`<div class="muted">to confirm</div>`}`],
      ['Period', (f) => f.period], ['State', (f) => pill(f.state)], ['History', history], ['', steps],
    ], item.filings, 'No date yet.'), writer ? button('schedule', 'Add date') : '')}
    ${panel('Evidence', table([
      ['Document', (e) => html`${e.withdrawn_at ? html`<s>${e.title}</s><div class="muted">Withdrawn: ${e.withdrawn_reason}</div>` : e.title}`],
      ['For', (e) => (e.filing_id ? `due ${filing(e.filing_id).due_on}` : 'the requirement')],
      ['Type', (e) => words(e.kind)],
      ['Added', (e) => html`${dateTime(e.added_at)}<div class="muted">${e.added_by}</div>`],
      ['', (e) => html`<div class="inline-actions">${e.filename ? button('get', 'Download', { id: e.id, name: e.filename }) : html`<span class="wrap">${e.location}</span>`}
        ${writer && !e.withdrawn_at && filing(e.filing_id)?.state !== 'completed' ? button('withdraw', 'Withdraw', { id: e.id }) : ''}</div>`],
    ], item.evidence, 'No documents yet.'), writer ? button('attach', 'Add evidence') : '')}`, {
    edit: () => ask('Edit item', itemFields(people, item).map((f) => ({ ...f, clear: !f.required })), async (v) => {
      await api.patch(`${C}/items/${id}`, { ...v, version: item.version });
      reload();
    }),
    assess: () => ask('Does this apply to the company?', [
      { name: 'applicability', label: 'Answer', required: true, options: ['applies', 'does_not_apply', 'undetermined'] },
      { name: 'reason', label: 'Why', type: 'textarea', required: true },
    ], (v) => send(`/items/${id}/applicability`, v)),
    reviewAssessment: () => giveReview('Review the assessment', `/items/${id}/applicability/review`),
    schedule: () => ask('Add date', [
      { name: 'due_on', label: 'Due on', type: 'date', required: true },
      { name: 'period', label: 'Period it covers' },
    ], (v) => send(`/items/${id}/filings`, v)),
    date: ({ id: f }) => ask('Set the due date', [
      { name: 'due_on', label: 'Due on', type: 'date', required: true, value: filing(f).due_on },
      { name: 'period', label: 'Period it covers', value: filing(f).period },
      { name: 'reason', label: 'How do you know?', required: true, hint: 'For example, the notice or portal page you checked.' },
    ], (v) => send(`/filings/${f}/date`, v)),
    prepare: ({ id: f }) => ask('Hand over', [
      { name: 'note', label: 'What was prepared', type: 'textarea', required: true, hint: 'Attach the papers first. Adding any later withdraws the review.' },
    ], (v) => send(`/filings/${f}/prepare`, v, 'Handed over')),
    review: ({ id: f }) => giveReview(`Review, due ${filing(f).due_on}`, `/filings/${f}/review`),
    complete: ({ id: f }) => ask('Record the submission', [
      { name: 'submitted_on', label: 'Submitted on', type: 'date', required: true },
      { name: 'reference', label: 'Acknowledgement number', required: true, hint: 'Attach the acknowledgement as evidence first.' },
    ], (v) => send(`/filings/${f}/complete`, v, 'Recorded')),
    question: () => download(`${C}/items/${id}/handoff`, `question-${id}.zip`),
    pack: ({ id: f }) => download(`${C}/filings/${f}/handoff`, `handoff-${f}.zip`),
    get: ({ id: e, name }) => download(`${C}/evidence/${e}/file`, name),
    withdraw: ({ id: e }) => ask('Withdraw this document', [{ name: 'reason', label: 'Reason', required: true }],
      (v) => send(`/evidence/${e}/withdraw`, v)),
    attach: () => ask('Add evidence', [
      { name: 'title', label: 'What it is', required: true },
      { name: 'kind', label: 'Type', required: true, value: 'supporting', options: ['supporting', 'acknowledgement'] },
      { name: 'filing_id', label: 'For', whole: true, options: item.filings.map((f) => [f.id, `Due ${f.due_on}`]), hint: 'Leave empty if it is about the requirement itself.' },
      { name: 'file', label: 'File, up to 15 MB', type: 'file' },
      { name: 'location', label: 'Or where it is kept' },
    ], async ({ file, location, ...v }) => {
      if (!file === !location) throw new Error('Choose a file, or say where the document is kept');
      if (file) await api.upload(`${C}/items/${id}/files`, file, { ...v, filename: file.name });
      else await api.post(`${C}/items/${id}/evidence`, { ...v, location });
      reload();
    }, 'Add'),
  });
}
