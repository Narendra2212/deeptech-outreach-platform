/* Prototype projects: milestones, what they wait for, what they cost and their proof.
   Designs, parts lists and test data stay in the engineering software. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, people, pill, reload, show, table } from '../ui.js';

const P = '/api/projects';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const link = (m) => html`<a href="#/projects/milestones/${String(m.id)}">${m.title}</a>`;
const head = (rest = '') => html`<h1>Prototype projects</h1><nav class="subtabs"><a href="#/projects">All projects</a>${rest}</nav>`;

export async function renderProjects(host, [first, id] = []) {
  if (first === 'milestones' && Number(id)) await renderMilestone(host, id);
  else if (Number(first)) await renderProject(host, first);
  else await renderList(host);
}

const projectFields = (v, owners, grants) => [
  { name: 'name', label: 'Name', required: true, value: v.name },
  { name: 'summary', label: 'What it must show', type: 'textarea', value: v.summary, clear: true },
  { name: 'owner_id', label: 'Looked after by', options: owners, whole: true, value: v.owner_id, clear: true },
  { name: 'starts_on', label: 'Starts', type: 'date', value: v.starts_on, clear: true },
  { name: 'target_on', label: 'Should be ready by', type: 'date', value: v.target_on, clear: true },
  { name: 'grant_application_id', label: 'Grant that pays for it', whole: true, value: v.grant_application_id, clear: true,
    options: grants.map((g) => [g.id, g.name]), hint: 'Only awarded grants are listed.' },
  { name: 'currency', label: 'Currency', required: true, value: v.currency ?? 'INR' },
];

async function renderList(host) {
  const [{ items }, soon, owners, choices] = await Promise.all([
    api.get(P), api.get(`${P}/milestones`, { within_days: 60 }), people(), api.get(`${P}/choices`),
  ]);
  const names = Object.fromEntries(owners);
  const writer = can('projects.write');
  show(host, html`${head()}
    <p class="muted">Deadlines, costs and proof for each prototype. Designs, parts lists and test data stay in the engineering software.</p>
    ${panel('Projects', table([
      ['Project', (p) => html`<a href="#/projects/${String(p.id)}">${p.name}</a><div class="muted">${p.summary}</div>`],
      ['State', (p) => pill(p.state)], ['Looked after by', (p) => names[p.owner_id]],
      ['Milestones', (p) => html`${p.progress.completed} of ${p.progress.milestones} finished${p.progress.late ? html`<div>${pill('late')} ${p.progress.late}</div>` : ''}`],
      ['Next date', (p) => p.progress.next_due_on],
      ['Planned cost', (p) => p.progress.planned_cost && money(p.progress.planned_cost, p.currency), 'num'],
    ], items, 'No projects yet.'), writer ? button('add', 'New project', {}, 'primary') : '')}
    ${panel('Next 60 days, all projects', milestoneTable(soon.items, names, true))}`, {
    add: () => ask('New project', projectFields({}, owners, choices.grants), async (v) => {
      const made = await api.post(P, v);
      window.location.hash = `#/projects/${made.id}`;
    }, 'Create'),
  });
}

const troubles = (m) => (m.problems.length ? html`<ul class="gaps">${m.problems.map((p) => html`<li>${p}</li>`)}</ul>` : '');

function milestoneTable(items, names, withProject = false) {
  const priced = items.some((m) => m.cost);
  return table([
    ['Milestone', (m) => html`${link(m)}${withProject ? html`<div class="muted">${m.project_name}</div>` : ''}${troubles(m)}`],
    ['State', (m) => pill(m.state)],
    ['Due', (m) => html`${m.due_on}${m.days_moved > 0 ? html`<div class="muted">moved ${m.days_moved} days later</div>` : ''}`],
    ['Looked after by', (m) => names[m.owner_id]],
    ['Waits for', (m) => m.waits_for.map((w) => html`<div>${w.title} ${w.state === 'completed' ? pill('completed') : ''}</div>`)],
    ...(priced ? [
      ['Planned', (m) => m.planned_cost && money(m.planned_cost, m.currency), 'num'],
      ['Billed and on order', (m) => m.cost && html`${money(m.cost.billed)} + ${money(m.cost.committed)}${m.cost.over ? html`<div>${pill('over budget')}</div>` : ''}`, 'num'],
    ] : []),
  ], items, 'No milestones here.');
}

const milestoneFields = (v, owners, others, grant) => [
  { name: 'title', label: 'Milestone', required: true, value: v.title },
  { name: 'done_when', label: 'Finished when', type: 'textarea', required: true, value: v.done_when,
    hint: 'Something another person can check. For example: paints 100 square metres without a refill.' },
  { name: 'due_on', label: 'Due', type: 'date', required: true, value: v.due_on },
  { name: 'starts_on', label: 'Starts', type: 'date', value: v.starts_on, clear: true },
  { name: 'owner_id', label: 'Looked after by', options: owners, whole: true, value: v.owner_id, clear: true },
  { name: 'planned_cost', label: 'Planned cost', value: v.planned_cost, clear: true, hint: 'Counts in the runway until it is ordered or billed.' },
  ...(grant ? [{ name: 'grant_milestone_id', label: 'Milestone promised to the funder', whole: true, value: v.grant_milestone_id, clear: true,
    options: grant.milestones.map((g) => [g.id, `${g.title}, by ${g.due_on}`]) }] : []),
  ...(others.length ? [{ name: 'waits_for', label: 'Waits for', type: 'checks', value: v.waits_for?.map((w) => w.id),
    options: others.map((m) => [m.id, m.title]) }] : []),
];

async function renderProject(host, id) {
  const url = `${P}/${id}`;
  const [p, owners, choices] = await Promise.all([api.get(url), people(), api.get(`${P}/choices`)]);
  const names = Object.fromEntries(owners);
  const writer = can('projects.write');
  const grant = choices.grants.find((g) => g.id === p.grant_application_id);
  const live = writer && p.state === 'active';
  const ahead = p.state === 'active' && p.plan.length ? await api.get(`${url}/forecast`) : null;
  const states = { active: ['paused', 'finished', 'cancelled'], paused: ['active', 'cancelled'], finished: ['active'], cancelled: ['active'] }[p.state];
  show(host, html`${head()}
    ${panel(html`${p.name} ${pill(p.state)}`, html`${p.summary ? html`<p>${p.summary}</p>` : ''}${facts([
      ['Looked after by', names[p.owner_id]], ['Starts', p.starts_on], ['Should be ready by', p.target_on],
      ['Finished', `${p.progress.completed} of ${p.progress.milestones} milestones`],
      ['Last planned date', p.progress.last_due_on],
      ['Grant', p.grant_application_id && html`<a href="#/grants/applications/${String(p.grant_application_id)}">${grant?.name ?? 'Open'}</a>`],
      ['Budgets', p.budgets.length > 0 && p.budgets.map((b) => html`<a href="#/spending/budgets/${String(b.id)}">${b.name}</a> `)],
    ])}`, writer ? html`<div class="inline-actions">${button('edit', 'Edit')}${button('state', 'Change state')}</div>` : '')}
    ${ahead?.moves.length ? panel('Where the plan is heading', html`
      <p>By its own dates, this plan can be ready on <strong>${ahead.ready_on}</strong>. It was planned for ${ahead.planned_on}.</p>
      ${ahead.deciding.length > 1 ? html`<p class="muted">What decides that date: ${ahead.deciding.map((d) => d.title).join(', then ')}. A day lost there is a day lost at the end.</p>` : ''}
      ${table([['Milestone', link], ['Due now', (m) => m.from], ['Can be ready', (m) => m.to], ['Because it waits for', (m) => m.because]], ahead.moves)}`,
    live ? button('take', 'Move the dates') : '') : ''}
    ${panel('Plan', milestoneTable(p.plan, names), live ? html`<div class="inline-actions">${p.plan.some((m) => m.state !== 'cancelled') ? '' : button('ready', 'Use a ready plan')}${button('add', 'Add milestone', {}, 'primary')}</div>` : '')}`, {
    take: async () => {
      if (!window.confirm(`Move ${ahead.moves.length} dates to what the forecast says? The first agreed dates stay on record.`)) return;
      await api.post(`${url}/forecast`, { moves: ahead.moves.map((m) => ({ id: m.id, to: m.to })) });
      toast('Dates moved');
      reload();
    },
    ready: () => ask('Use a ready plan', [
      { name: 'template', label: 'Plan', required: true, options: choices.plans.map((t) => [t.key, t.name]) },
      { name: 'starts_on', label: 'Starting on', type: 'date', required: true, value: p.starts_on ?? today(), hint: 'The dates are only an even spread. Change them to fit.' },
    ], async (v) => { await api.post(`${url}/plan`, v); reload(); }, 'Add its milestones'),
    edit: () => ask('Edit project', projectFields(p, owners, choices.grants), async (v) => { await api.patch(url, v); reload(); }),
    state: () => ask('Change state', [
      { name: 'state', label: 'New state', required: true, options: states },
      { name: 'reason', label: 'Reason', type: 'textarea', required: true },
    ], async (v) => { await api.post(`${url}/state`, v); reload(); }),
    add: () => ask('Add milestone', milestoneFields({}, owners, p.plan.filter((m) => m.state !== 'cancelled'), grant), async (v) => {
      await api.post(`${url}/milestones`, v);
      reload();
    }, 'Add'),
  });
}

/** What was said about the latest request, so a refusal is not a mystery. */
export const said = (approval) => (approval?.decisions ?? []).map((d) => html`<p class="${d.approved ? 'muted' : 'gaps'}">${d.approved ? 'Approved' : 'Refused'} by ${d.by}${d.reason ? `: ${d.reason}` : ''}</p>`);

async function renderMilestone(host, id) {
  const url = `${P}/milestones/${id}`;
  const m = await api.get(url);
  const [p, owners, choices] = await Promise.all([api.get(`${P}/${m.project_id}`), people(), api.get(`${P}/choices`)]);
  const names = Object.fromEntries(owners);
  const writer = can('projects.write');
  const open = writer && ['planned', 'in_progress'].includes(m.state);
  const checking = m.state === 'pending_approval';
  const approved = checking && m.approval?.state === 'approved';
  const grant = choices.grants.find((g) => g.id === p.grant_application_id);
  const cash = (v) => v && money(v, m.currency);
  const send = async (method, path, body, done) => {
    await api[method](`${url}${path}`, body);
    if (done) toast(done);
    reload();
  };
  show(host, html`${head(html`<a href="#/projects/${String(m.project_id)}">${m.project_name}</a>`)}
    ${panel(html`${m.title} ${pill(m.state)}`, html`${troubles(m)}${facts([
      ['Finished when', m.done_when], ['Due', m.due_on], ['First agreed date', m.first_due_on !== m.due_on && m.first_due_on], ['Starts', m.starts_on],
      ['Looked after by', names[m.owner_id]],
      ['Waits for', m.waits_for.length > 0 && m.waits_for.map((w) => html`<div>${link(w)} ${pill(w.state)}</div>`)],
      ['Others wait for it', m.needed_by.length > 0 && m.needed_by.map((w) => html`<div>${link(w)}</div>`)],
      ['Promised to the funder', m.grant_milestone && html`<a href="#/grants/applications/${String(m.grant_milestone.application_id)}">${m.grant_milestone.title}</a>, by ${m.grant_milestone.due_on}${m.grant_milestone.completed_on ? ', reported here as complete' : ''}`],
      ['Cancelled because', m.closed_reason],
    ])}`, open ? html`<div class="inline-actions">${button('edit', 'Edit')}${m.state === 'planned' ? button('start', 'Start') : ''}${button('cancel', 'Cancel it')}</div>` : '')}
    ${m.cost ? panel('Cost', html`${facts([
      ['Planned', cash(m.planned_cost)], ['On order', cash(m.cost.committed)], ['Billed', cash(m.cost.billed)], ['Paid', cash(m.cost.paid)],
    ])}${m.cost.over ? html`<p>${pill('over budget')} Bills and orders have passed the planned cost.</p>` : ''}
      <p class="hint">Counted from <a href="#/spending/purchases">purchases</a> and <a href="#/spending/bills">bills</a> put on this milestone.</p>`) : ''}
    ${panel('Proof', html`${table([
      ['Proof', (x) => html`${x.title}<div class="muted">${x.filename ?? x.location}</div>`], ['Added', (x) => html`${dateTime(x.added_at)}<div class="muted">${x.added_by}</div>`],
      ['', (x) => html`<div class="inline-actions">${x.filename ? button('get', 'Download', { id: x.id, name: x.filename }) : ''}${open ? button('drop', 'Remove', { id: x.id }) : ''}</div>`],
    ], m.proofs, 'No proof yet. Attach a file, or say where a larger record is kept.')}
      ${facts([['How it was met', m.evidence], ['Finished on', m.completed_on], ['Accepted by', m.completed_by]])}
      ${said(m.approval)}
      ${checking && !approved && m.approval?.state !== 'rejected' ? html`<p class="muted">Another person is checking the proof. It cannot change meanwhile.</p>` : ''}`,
    html`<div class="inline-actions">${open ? html`${button('file', 'Attach file')}${button('place', 'Say where it is')}${m.proofs.length ? button('submit', 'Hand in the proof', {}, 'small primary') : ''}` : ''}
      ${writer && approved ? button('complete', 'Record as finished', {}, 'small primary') : ''}${writer && checking ? button('back', 'Take it back') : ''}</div>`)}
    ${m.state === 'completed' ? panel('Who may hear of it', html`${facts([
      ['Investors may be told', m.investor_note ?? 'Nothing yet'], ['Wording agreed by', m.investor_cleared_by],
    ])}<p class="hint">Only this wording goes into the investor update that the AI agent drafts. Sending the update needs its own approval.</p>`,
    html`<div class="inline-actions">${can('projects.approve') ? button('note', m.investor_note ? 'Change wording' : 'Allow for investors') : ''}
      ${m.investor_note && can('projects.approve') ? button('unnote', 'Stop using it') : ''}
      ${m.grant_milestone && !m.grant_milestone.completed_on && writer && can('fundraising.write') ? button('report', 'Copy proof to the grant', {}, 'small primary') : ''}</div>`) : ''}`, {
    edit: () => ask('Edit milestone', milestoneFields(m, owners, p.plan.filter((x) => x.id !== m.id && (x.state !== 'cancelled' || m.waits_for.some((w) => w.id === x.id))), grant),
      (v) => send('patch', '', v)),
    start: () => send('post', '/start'),
    cancel: () => ask('Cancel this milestone', [{ name: 'reason', label: 'Reason', type: 'textarea', required: true }], (v) => send('post', '/cancel', v), 'Cancel milestone'),
    file: () => ask('Attach proof', [
      { name: 'title', label: 'What it shows', required: true }, { name: 'file', label: 'File, up to 15 MB', type: 'file', required: true },
    ], async ({ file, title }) => { await api.upload(`${url}/files`, file, { title, filename: file.name }); reload(); }, 'Attach'),
    place: () => ask('Where the proof is', [
      { name: 'title', label: 'What it shows', required: true }, { name: 'location', label: 'Link or place', required: true },
    ], (v) => send('post', '/proofs', v)),
    get: ({ id: pid, name }) => download(`${url}/files/${pid}`, name),
    drop: ({ id: pid }) => send('del', `/proofs/${pid}`),
    submit: () => ask('Hand in the proof', [
      { name: 'evidence', label: `How this was met: ${m.done_when}`, type: 'textarea', required: true, value: m.evidence },
      { name: 'completed_on', label: 'Finished on', type: 'date', required: true, value: today() },
    ], (v) => send('post', '/submit', v, 'Someone else checks it now'), 'Send for checking'),
    back: () => send('post', '/take-back'),
    complete: () => send('post', '/complete', undefined, 'Milestone finished'),
    note: () => ask('What investors may be told', [
      { name: 'note', label: 'Exact wording', type: 'textarea', required: true, value: m.investor_note, hint: 'Say only what the proof shows.' },
    ], (v) => send('put', '/investor-note', v)),
    unnote: () => send('put', '/investor-note', { note: null }),
    report: () => send('post', '/report-to-grant', undefined, 'Copied. Now report it to the funder yourself.'),
  });
}
