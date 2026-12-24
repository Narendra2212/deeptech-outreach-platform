/* Projects: milestones and tasks, the time line, the work plan, what they cost and their proof.
   Designs, parts lists and test data stay in the engineering software. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, people, pill, reload, show, table, words } from '../ui.js';
import { newTask, taskLink } from './tasks.js';

const P = '/api/projects';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const link = (m) => html`<a href="#/projects/milestones/${String(m.id)}">${m.title}</a>`;
const head = (rest = '') => html`<h1>Projects</h1><nav class="subtabs"><a href="#/projects">All projects</a>${rest}</nav>`;

export async function renderProjects(host, [first, id] = []) {
  if (first === 'milestones' && Number(id)) await renderMilestone(host, id);
  else if (Number(first) && id === 'work') await renderWork(host, first);
  else if (Number(first)) await renderProject(host, first);
  else await renderList(host);
}

const KINDS = ['prototype', 'grant', 'pilot', 'fundraising', 'sales', 'marketing', 'event', 'company', 'other'];

const projectFields = (v, owners, grants, teams) => [
  { name: 'name', label: 'Name', required: true, value: v.name },
  { name: 'kind', label: 'Kind', required: true, value: v.kind ?? 'prototype', options: KINDS },
  { name: 'summary', label: 'What it must show or bring', type: 'textarea', value: v.summary, clear: true },
  { name: 'owner_id', label: 'Looked after by', options: owners, whole: true, value: v.owner_id, clear: true },
  { name: 'team_id', label: 'Team', options: teams, whole: true, value: v.team_id, clear: true, hint: 'Tasks nobody has go to this team.' },
  { name: 'starts_on', label: 'Starts', type: 'date', value: v.starts_on, clear: true },
  { name: 'target_on', label: 'Should be ready by', type: 'date', value: v.target_on, clear: true },
  { name: 'grant_application_id', label: 'Grant that pays for it', whole: true, value: v.grant_application_id, clear: true,
    options: grants.map((g) => [g.id, g.name]), hint: 'Only awarded grants are listed.' },
  { name: 'currency', label: 'Currency', required: true, value: v.currency ?? 'INR' },
];

const teamOptions = async () => (await api.get('/api/teams')).items.filter((t) => t.is_active).map((t) => [t.id, t.name]);

async function renderList(host) {
  const [{ items }, soon, owners, choices, teams] = await Promise.all([
   
    api.get(P), api.get(`${P}/milestones`, { within_days: 60 }), people(), api.get(`${P}/choices`), teamOptions(),
  ]);
  const names = Object.fromEntries(owners);
  const writer = can('projects.write');
  show(host, html`${head()}
    <p class="muted">Milestones, tasks, deadlines, costs and proof for each project. Designs, parts lists and test data stay in the engineering software.</p>
    ${panel('Projects', table([
      ['Project', (p) => html`<a href="#/projects/${String(p.id)}">${p.name}</a><div class="muted">${p.summary}</div>`],
      ['Kind', (p) => words(p.kind)], ['State', (p) => pill(p.state)], ['Looked after by', (p) => names[p.owner_id]],
      ['Milestones', (p) => html`${p.progress.completed} of ${p.progress.milestones} finished${p.progress.late ? html`<div>${pill('late')} ${p.progress.late}</div>` : ''}`],
      ['Next date', (p) => p.progress.next_due_on],
      ['Planned cost', (p) => p.progress.planned_cost && money(p.progress.planned_cost, p.currency), 'num'],
    ], items, 'No projects yet.'), writer ? button('add', 'New project', {}, 'primary') : '')}
    ${panel('Next 60 days, all projects', milestoneTable(soon.items, names, true))}`, {
    add: () => ask('New project', projectFields({}, owners, choices.grants, teams), async (v) => {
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
  const [p, owners, choices, teams, line] = await Promise.all([api.get(url), people(), api.get(`${P}/choices`), teamOptions(), api.get(`${url}/timeline`)]);
  const names = Object.fromEntries(owners);
  const writer = can('projects.write');
  const grant = choices.grants.find((g) => g.id === p.grant_application_id);
  const live = writer && p.state === 'active';
  const ahead = p.state === 'active' && p.plan.length ? await api.get(`${url}/forecast`) : null;
  const states = { active: ['paused', 'finished', 'cancelled'], paused: ['active', 'cancelled'], finished: ['active'], cancelled: ['active'] }[p.state];
  show(host, html`${head()}
    ${panel(html`${p.name} ${pill(p.state)}`, html`${p.summary ? html`<p>${p.summary}</p>` : ''}${facts([
      ['Kind', words(p.kind)], ['Looked after by', names[p.owner_id]], ['Team', Object.fromEntries(teams)[p.team_id]], ['People in it', p.members.map((m) => m.full_name).join(', ')], ['Starts', p.starts_on], ['Should be ready by', p.target_on],
      ['Finished', `${p.progress.completed} of ${p.progress.milestones} milestones`],
      ['Last planned date', p.progress.last_due_on],
      ['Grant', p.grant_application_id && html`<a href="#/grants/applications/${String(p.grant_application_id)}">${grant?.name ?? 'Open'}</a>`],
      ['Budgets', p.budgets.length > 0 && p.budgets.map((b) => html`<a href="#/spending/budgets/${String(b.id)}">${b.name}</a> `)],
    ])}`, writer ? html`<div class="inline-actions">${button('edit', 'Edit')}${button('members', 'Choose people')}${button('state', 'Change state')}</div>` : '')}
    ${line.milestones.length + line.other_tasks.length ? panel('Time line', chart(line)) : ''}
    ${ahead?.moves.length ? panel('Where the plan is heading', html`
      <p>By its own dates, this plan can be ready on <strong>${ahead.ready_on}</strong>. It was planned for ${ahead.planned_on}.</p>
      ${ahead.deciding.length > 1 ? html`<p class="muted">What decides that date: ${ahead.deciding.map((d) => d.title).join(', then ')}. A day lost there is a day lost at the end.</p>` : ''}
      ${table([['Milestone', link], ['Due now', (m) => m.from], ['Can be ready', (m) => m.to], ['Because it waits for', (m) => m.because]], ahead.moves)}`,
    live ? button('take', 'Move the dates') : '') : ''}
    ${panel('Plan', milestoneTable(p.plan, names), live ? html`<div class="inline-actions">${p.plan.some((m) => m.state !== 'cancelled') ? '' : button('ready', 'Use a ready plan')}${button('add', 'Add milestone', {}, 'primary')}</div>` : '')}
    ${panel('Tasks', html`${table([
      ['Milestone', (r) => r.title], ['Finished', (r) => `${r.done} of ${r.all}`],
    ], [...p.plan.map((m) => ({ title: m.title, ...p.work[m.id] })), { title: 'Without a milestone', ...p.work[0] }].filter((r) => r.all), 'No tasks yet.')}
      <p><a href="#/tasks/project/${String(p.id)}">See them on the board</a></p>`,
    html`<div class="inline-actions">${p.state === 'active' ? html`<a href="#/projects/${String(p.id)}/work">Plan the work</a>${button('task', 'New task', {}, 'small primary')}` : ''}</div>`)}`, {
    task: () => newTask({ project_id: p.id, team_id: p.team_id }),
    members: () => ask('People in this project', [
      { name: 'members', label: 'They see its tasks and can be given some', type: 'checks', value: p.members.map((m) => m.id), options: owners },
    ], async (v) => { await api.put(`${url}/members`, v); reload(); }),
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
    edit: () => ask('Edit project', projectFields(p, owners, choices.grants, teams), async (v) => { await api.patch(url, v); reload(); }),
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

const DAY = 86_400_000;

/** Bars on one line of days. The tables beside it say the same in words. */
function chart(t) {
  const from = Date.parse(t.from) - 3 * DAY;
  const span = Math.max(Date.parse(t.until) + 4 * DAY - from, 14 * DAY);
  const x = (d) => `${((Date.parse(d) - from) / span * 100).toFixed(2)}%`;
  const wide = (a, b) => `${((Date.parse(b) + DAY - Date.parse(a)) / span * 100).toFixed(2)}%`;
  const marks = [];
  const step = Math.max(1, Math.ceil(span / DAY / 31 / 10));
  for (const d = new Date(from); d < from + span; d.setUTCMonth(d.getUTCMonth() + step)) {
    d.setUTCDate(1);
    if (d >= from) marks.push(d.toISOString().slice(0, 10));
  }
  const now = html`<span class="now" style="left:${x(t.today)}"></span>`;
  const row = (r, kind, name, tip) => html`<div class="line ${kind}" title="${tip}"><span>${name}</span><span class="track">${now}
    ${r.due_on ? html`<span class="bar ${r.state === 'completed' ? 'done' : r.is_late ? 'late' : ''}" style="left:${x(r.starts_on)};width:${wide(r.starts_on, r.due_on)}"></span>` : ''}
    ${r.forecast ? html`<span class="ghost" style="left:${x(r.forecast)}"></span>` : ''}</span></div>`;
  const tip = (r) => `${r.title}: ${r.due_on ? `${r.starts_on} to ${r.due_on}` : 'no date'}, ${words(r.state)}${r.is_late ? ', late' : ''}${r.who ? `, ${r.who}` : ''}${r.forecast ? `. Can be ready ${r.forecast}` : ''}`;
  const tasks = (list) => list.map((r) => row(r, 'task', html`<a href="#/tasks/${String(r.id)}">${r.title}</a>`, tip(r)));
  return html`<div class="timeline"><div class="rows">
    <div class="line"><span></span><span class="track">${marks.map((d) => html`<span class="mark" style="left:${x(d)}">${new Date(d).toLocaleDateString('en', { month: 'short', year: '2-digit', timeZone: 'UTC' })}</span>`)}</span></div>
    ${t.milestones.map((m) => html`${row(m, 'step', html`${link(m)}${m.decides_the_end ? ' ◆' : ''}`, tip(m))}${tasks(m.tasks)}`)}
    ${t.other_tasks.length ? html`<div class="line step"><span>Without a milestone</span><span class="track">${now}</span></div>${tasks(t.other_tasks)}` : ''}</div></div>
    <p class="legend"><span><i class="plan"></i>planned</span><span><i class="done"></i>finished</span><span><i class="late"></i>late</span>
      <span><i class="today"></i>today</span><span><i class="may"></i>when it can be ready</span><span>◆ decides the end date</span></p>`;
}

/** Who does what when: a proposal from hours, order and days away. */
async function renderWork(host, id) {
  const url = `${P}/${id}`;
  const [p, plan, owners] = await Promise.all([api.get(url), api.get(`${url}/work-plan`), people()]);
  const names = Object.fromEntries(owners);
  const placed = plan.items.filter((t) => t.due_on);
  const moved = placed.filter((t) => t.due_on !== t.now_due);
  show(host, html`${head(html`<a href="#/projects/${id}">${p.name}</a>`)}
    ${panel('Plan the work', html`<p>${plan.ready_on ? html`With the people and hours there are, the open tasks can be finished on <strong>${plan.ready_on}</strong>.` : 'There are no open tasks to plan.'}</p>
      <p class="muted">Worked out from each task’s hours, what it waits for, who does it, their other work and their days away. Nothing changes until you take the dates over.</p>
      ${table([
        ['Task', (t) => html`${taskLink(t)}<div class="muted">${t.milestone}</div>`], ['Who', (t) => names[t.assignee_id]],
        ['Begins', (t) => t.starts_on], ['Finished', (t) => t.due_on], ['Due now', (t) => t.now_due],
        ['To know', (t) => html`${t.is_problem ? pill('check') : ''}${t.notes.map((n) => html`<div>${n}</div>`)}`],
      ], plan.items, 'No open tasks.')}`, can('projects.write') && moved.length ? button('take', 'Take these dates over', {}, 'primary') : '')}`, {
    take: async () => {
      if (!window.confirm(`Set the dates of ${moved.length} tasks as proposed?`)) return;
      const { moved: n } = await api.post(`${url}/work-plan`, { dates: placed.map((t) => ({ id: t.id, due_on: t.due_on })) });
      toast(`${n} tasks have new dates`);
      reload();
    },
  });
}

/** What was said about the latest request, so a refusal is not a mystery. */
export const said = (approval) => (approval?.decisions ?? []).map((d) => html`<p class="${d.approved ? 'muted' : 'gaps'}">${d.approved ? 'Approved' : 'Refused'} by ${d.by}${d.reason ? `: ${d.reason}` : ''}</p>`);

async function renderMilestone(host, id) {
  const url = `${P}/milestones/${id}`;
  const m = await api.get(url);
  const [p, owners, choices, tasks] = await Promise.all([
    api.get(`${P}/${m.project_id}`), people(), api.get(`${P}/choices`), api.get('/api/tasks', { milestone_id: id, include_closed: true, limit: 200 }),
  ]);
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
    ${panel('Tasks', table([
      ['Task', taskLink], ['State', (t) => pill(t.is_overdue ? 'overdue' : t.state)], ['Who', (t) => names[t.assignee_id]], ['Due', (t) => t.due_at?.slice(0, 10)],
    ], tasks.items.filter((t) => t.kind !== 'milestone'), 'No tasks yet.'), open ? button('task', 'New task') : '')}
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
    task: () => newTask({ project_id: m.project_id, milestone_id: m.id, team_id: p.team_id, due_at: m.due_on }),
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
