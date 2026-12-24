/* Task planner: lists, board, calendar, workload, repeating tasks, and one task's page. */

import { api, date, dateTime } from '../api.js';
import { state, toast } from '../app.js';
import { ask, button, download, facts, html, panel, pill, reload, show, table, words } from '../ui.js';

const T = '/api/tasks';
const VIEWS = ['list', 'board', 'calendar', 'workload', 'repeats'];
const PRIORITIES = ['low', 'medium', 'high', 'critical'];
const STATES = ['backlog', 'ready', 'in_progress', 'blocked', 'review', 'completed', 'cancelled'];
const COLUMNS = ['ready', 'in_progress', 'blocked', 'review', 'completed'];
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const lines = (text) => (text ?? '').split('\n').map((l) => l.trim()).filter(Boolean);
const commas = (text) => (text ?? '').split(',').map((l) => l.trim()).filter(Boolean);
export const taskLink = (t) => html`<a href="#/tasks/${String(t.id)}"><strong>${t.title}</strong></a>`;

/** What the lists are narrowed to. Kept while the person moves between the views. */
let chosen = { mine: 'true' };

export const taskChoices = () => api.get(`${T}/choices`);

export function taskFields(c, t = {}, { isNew = false } = {}) {
  const fields = [
    { name: 'title', label: 'Task', required: true, value: t.title },
    { name: 'description', label: 'Details', type: 'textarea', value: t.description },
    { name: 'assignee_id', label: 'Assigned to', options: c.people.map((p) => [p.id, p.full_name]), whole: true, value: t.assignee_id },
    ...(isNew ? [{ name: 'choose_for_me', label: 'Choose the person for me', type: 'checkbox', hint: 'Looks at skills, hours free and days away.' }] : []),
    { name: 'team_id', label: 'Team', options: c.teams.map((x) => [x.id, x.name]), whole: true, value: t.team_id },
    ...(c.projects.length ? [
      { name: 'project_id', label: 'Project', options: c.projects.map((p) => [p.id, p.name]), whole: true, value: t.project_id },
      { name: 'milestone_id', label: 'Milestone', whole: true, value: t.milestone_id,
        options: c.projects.flatMap((p) => p.milestones.map((m) => [m.id, `${p.name}: ${m.title}`])) },
    ] : []),
    { name: 'priority', label: 'Priority', options: PRIORITIES, value: t.priority ?? 'medium', required: true },
    { name: 'starts_on', label: 'Starts', type: 'date', value: t.starts_on },
    { name: 'due_at', label: 'Due', type: 'date', value: t.due_at?.slice(0, 10) },
    { name: 'estimate_hours', label: 'Hours it takes', value: t.estimate_hours, hint: 'An estimate lets the platform see who has room.' },
    { name: 'labels', label: 'Labels', value: t.labels?.join(', '), hint: 'Separate with commas. A label that is somebody’s skill brings the task to them.' },
    { name: 'reviewer_id', label: 'Checked by', options: c.people.map((p) => [p.id, p.full_name]), whole: true, value: t.reviewer_id, hint: 'Then only this person can complete it.' },
    { name: 'acceptance_criteria', label: 'Done when', type: 'textarea', value: t.acceptance_criteria, hint: 'If filled in, the task cannot be completed without evidence.' },
    ...(isNew ? [{ name: 'checks', label: 'Checklist, one on each line', type: 'textarea' }] : []),
    { name: 'is_private', label: 'Private: only the people on it see it', type: 'checkbox', value: t.is_private },
  ];
  return isNew ? fields : fields.map((f) => ({ ...f, clear: !f.required && !f.type?.startsWith('check') }));
}

/** From the form to what the server takes. */
export function taskBody({ labels, checks, ...v }, { isNew = false } = {}) {
  return { ...v, labels: commas(labels), ...(isNew ? { checks: lines(checks) } : {}) };
}

export async function newTask(preset = {}, after = reload) {
  const c = await taskChoices();
  ask('New task', taskFields(c, preset, { isNew: true }), async (v) => {
    const { parent_id, subject_type, subject_id } = preset;
    await api.post(T, { ...taskBody(v, { isNew: true }), parent_id, subject_type, subject_id });
    toast('Task added');
    after();
  }, 'Add');
}

export async function renderTasks(host, [first = 'list', second] = []) {
  if (Number(first)) return renderTask(host, first);
  if (['project', 'team'].includes(first) && Number(second)) {
    chosen = { [`${first}_id`]: second };
    return renderLists(host, 'board');
  }
  const view = VIEWS.includes(first) ? first : 'list';
  if (view === 'workload') return renderWorkload(host);
  if (view === 'repeats') return renderRepeats(host);
  return renderLists(host, view, second);
}

const head = (current) => html`<h1>Task planner</h1><nav class="subtabs">${VIEWS.map((v) => html`<a href="#/tasks/${v}" class="${v === current ? 'active' : ''}">${v}</a>`)}</nav>`;

/* -- list, board and calendar --------------------------------------------- */

const select = (name, label, options) => html`<select data-filter="${name}" aria-label="${label}">
  <option value="">${label}: any</option>
  ${options.map(([key, text]) => html`<option value="${key}" ${String(key) === String(chosen[name] ?? '') ? html`selected` : ''}>${text}</option>`)}</select>`;

function filters(c) {
  return html`<div class="filters">
    ${select('mine', 'Whose', [['true', 'My tasks']])}
    ${select('unassigned', 'Taken', [['true', 'Nobody has it']])}
    ${select('assignee_id', 'Person', c.people.map((p) => [p.id, p.full_name]))}
    ${select('team_id', 'Team', c.teams.map((t) => [t.id, t.name]))}
    ${c.projects.length ? select('project_id', 'Project', c.projects.map((p) => [p.id, p.name])) : ''}
    ${select('late', 'When', [['true', 'Late']])}
    <input data-filter="label" aria-label="Label" placeholder="Label" value="${chosen.label ?? ''}" />
    <input data-filter="q" type="search" aria-label="Words" placeholder="Words" value="${chosen.q ?? ''}" /></div>`;
}

function listen(host) {
  for (const node of host.querySelectorAll('[data-filter]')) {
    node.addEventListener('change', () => {
      const name = node.dataset.filter;
      chosen = { ...chosen, [name]: node.value };
      // A person of one's own choice replaces “my tasks”.
      if (node.value && ['assignee_id', 'unassigned', 'team_id', 'project_id'].includes(name)) delete chosen.mine;
      if (node.value && name === 'mine') { delete chosen.assignee_id; delete chosen.unassigned; }
      reload();
    });
  }
}

const move = async (id, to) => {
  await api.patch(`${T}/${id}`, { state: to });
  reload();
};

async function renderLists(host, view, second) {
  const c = await taskChoices();
  const names = Object.fromEntries(c.people.map((p) => [p.id, p.full_name]));
  const teams = Object.fromEntries(c.teams.map((t) => [t.id, t.name]));
  const who = (t) => names[t.assignee_id] ?? (t.team_id ? html`${teams[t.team_id]} <span class="muted">(nobody yet)</span>` : '');
  const top = html`${head(view)}${filters(c)}`;
  const add = button('add', 'New task', {}, 'primary');
  // A filter set by address belongs to what is new as well.
  const preset = { project_id: chosen.project_id, team_id: chosen.team_id };
  const actions = { add: () => newTask(preset) };

  if (view === 'calendar') {
    const month = /^\d{4}-\d{2}$/.test(second ?? '') ? second : today().slice(0, 7);
    const [y, m] = month.split('-').map(Number);
    const iso = (d) => d.toISOString().slice(0, 10);
    const first = new Date(Date.UTC(y, m - 1, 1));
    const start = new Date(first); start.setUTCDate(1 - ((first.getUTCDay() + 6) % 7));
    const days = Array.from({ length: 42 }, (_, n) => { const d = new Date(start); d.setUTCDate(d.getUTCDate() + n); return iso(d); });
    const to = (n) => iso(new Date(Date.UTC(y, m - 1 + n, 1))).slice(0, 7);
    const [{ items }, away] = await Promise.all([
      api.get(T, { ...chosen, due_from: days[0], due_until: days[41], include_closed: true, limit: 500 }), api.get(`${T}/away`),
    ]);
    show(host, html`${top}<div class="panel"><div class="panel-head"><h2>${first.toLocaleDateString('en', { month: 'long', year: 'numeric', timeZone: 'UTC' })}</h2>
      <div class="inline-actions"><a href="#/tasks/calendar/${to(-1)}">Earlier</a><a href="#/tasks/calendar/${to(1)}">Later</a>${add}</div></div>
      <div class="month">${['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d) => html`<div class="name">${d}</div>`)}
      ${days.map((d) => html`<div class="${d.startsWith(month) ? '' : 'other'} ${d === today() ? 'now' : ''}">${String(Number(d.slice(8)))}
        ${away.items.filter((a) => a.starts_on <= d && a.ends_on >= d).map((a) => html`<div class="muted">${a.full_name} away</div>`)}
        ${items.filter((t) => date(t.due_at) === d).map((t) => html`<a class="${t.is_overdue ? 'late' : ''} ${t.state === 'completed' ? 'done-line' : ''}" href="#/tasks/${String(t.id)}">${t.title}</a>`)}</div>`)}</div></div>`, actions);
  } else if (view === 'board') {
    const [{ items }, done] = await Promise.all([
      api.get(T, { ...chosen, limit: 500 }), chosen.late ? { items: [] } : api.get(T, { ...chosen, state: 'completed', limit: 500 }),
    ]);
    const recent = done.items.sort((a, b) => b.completed_at.localeCompare(a.completed_at)).slice(0, 20);
    const all = [...items, ...recent];
    const of = (col) => all.filter((t) => t.state === col || (col === 'ready' && t.state === 'backlog'));
    show(host, html`${top}<div class="inline-actions">${add}</div><p class="muted spaced">Drag a card, or choose its new state. Finished shows the latest 20.</p>
      <div class="board">${COLUMNS.map((col) => html`<section data-column="${col}"><h2>${{ ready: 'To do', completed: 'Finished' }[col] ?? words(col)} (${String(of(col).length)})</h2>
        ${of(col).map((t) => html`<div class="card" draggable="true" data-id="${String(t.id)}">${taskLink(t)}
          <div class="muted">${who(t)}${t.due_at ? html` · ${date(t.due_at)}` : ''}</div>
          ${t.is_overdue ? pill('overdue') : ''} ${['high', 'critical'].includes(t.priority) ? html`<span class="pill neutral">${t.priority}</span>` : ''}
          <select data-move="${String(t.id)}" aria-label="Move ${t.title}"><option value="">Move to…</option>
            ${COLUMNS.filter((x) => x !== col).map((x) => html`<option value="${x}">${{ ready: 'to do', completed: 'finished' }[x] ?? words(x)}</option>`)}</select></div>`)}</section>`)}</div>`, actions);
    const go = (id, to) => move(id, to).catch((e) => { toast(e.message, 'bad'); reload(); });
    for (const n of host.querySelectorAll('[data-move]')) n.addEventListener('change', () => n.value && go(n.dataset.move, n.value));
    for (const n of host.querySelectorAll('[draggable]')) n.addEventListener('dragstart', (e) => e.dataTransfer.setData('text/plain', n.dataset.id));
    for (const col of host.querySelectorAll('[data-column]')) {
      col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('over'); });
      col.addEventListener('dragleave', () => col.classList.remove('over'));
      col.addEventListener('drop', (e) => {
        e.preventDefault();
        col.classList.remove('over');
        const task = all.find((t) => String(t.id) === e.dataTransfer.getData('text/plain'));
        if (task && task.state !== col.dataset.column) go(task.id, col.dataset.column);
      });
    }
  } else {
    const { items, total } = await api.get(T, { ...chosen, limit: 200 });
    show(host, html`${top}${panel(`${total} open tasks`, html`${table([
      ['', (t) => html`<input type="checkbox" data-pick="${String(t.id)}" aria-label="Choose ${t.title}" />`],
      ['Task', (t) => html`${taskLink(t)}${t.labels.length ? html`<div class="muted">${t.labels.join(', ')}</div>` : ''}`],
      ['State', (t) => html`${pill(t.state)} ${t.is_overdue ? pill('overdue') : ''}`], ['Priority', (t) => t.priority],
      ['Who', (t) => html`${who(t)}${t.assigned_because ? html`<div class="muted">chosen: ${t.assigned_because}</div>` : ''}`],
      ['Due', (t) => t.due_at && date(t.due_at)],
    ], items, 'No tasks here.')}${total > items.length ? html`<p class="muted">The first ${String(items.length)} are shown. Narrow the list to see the others.</p>` : ''}`,
    html`<div class="inline-actions">${items.length ? button('assign', 'Assign chosen') : ''}${add}</div>`)}`, {
      ...actions,
      assign: () => {
        const ids = [...host.querySelectorAll('[data-pick]:checked')].map((n) => Number(n.dataset.pick));
        if (!ids.length) throw new Error('Tick the tasks first');
        ask(`Assign ${ids.length} tasks`, [
          { name: 'assignee_id', label: 'To', whole: true, options: c.people.map((p) => [p.id, p.full_name]) },
          { name: 'team_id', label: 'Team', whole: true, options: c.teams.map((t) => [t.id, t.name]) },
          { name: 'choose_for_me', label: 'Choose the person for me', type: 'checkbox', hint: 'Looks at skills, hours free and days away.' },
        ], async (v) => {
          const r = await api.post(`${T}/assign`, { ids, ...v });
          toast(`${r.done.length} assigned${r.refused.length ? `. Not assigned: ${r.refused.map((x) => x.why).join('; ')}` : ''}`, r.refused.length ? 'bad' : 'ok');
          reload();
        }, 'Assign');
      },
    });
  }
  listen(host);
}

/* -- workload and days away ------------------------------------------------ */

async function renderWorkload(host) {
  const [load, away, c] = await Promise.all([api.get(`${T}/workload`), api.get(`${T}/away`), taskChoices()]);
  const seen = new Set(load.items.map((p) => p.user_id));
  show(host, html`${head('workload')}
    ${load.nobody_has ? html`<div class="banner info">${String(load.nobody_has)} tasks have nobody. Choose “Nobody has it” in the <a href="#/tasks/list">list</a> to give them out.</div>` : ''}
    ${panel(`How full everyone is until ${load.until}`, html`${table([
      ['Who', (p) => html`${p.full_name}<div class="muted">${p.skills.join(', ')}</div>`],
      ['Hours taken', (p) => html`<div class="load ${p.is_over ? 'over' : ''}"><i style="width:${String(Math.min(100, p.hours_there ? Math.round((100 * p.hours_taken) / p.hours_there) : (p.hours_taken ? 100 : 0)))}%"></i></div>
        ${String(p.hours_taken)} of ${String(p.hours_there)} ${p.is_over ? pill('over the limit') : ''}`],
      ['Tasks', (p) => String(p.tasks), 'num'], ['Late', (p) => (p.late ? html`${pill('late')} ${String(p.late)}` : '')],
      ['Away', (p) => p.away.map((a) => html`<div>${a.starts_on} to ${a.ends_on}</div>`)],
    ], load.items)}<p class="hint">Hours come from the tasks’ estimates. A task without one counts as three hours.</p>`)}
    ${panel('Days away', table([
      ['Who', (a) => a.full_name], ['From', (a) => a.starts_on], ['Until', (a) => a.ends_on],
      ['', (a) => (seen.has(a.user_id) ? button('drop', 'Remove', { id: a.id }) : '')],
    ], away.items, 'None entered.'), button('add', 'Enter days', {}, 'primary'))}`, {
    add: () => ask('Enter days away', [
      { name: 'user_id', label: 'Who', whole: true, required: true, value: state.me.user_id, options: c.people.filter((p) => seen.has(p.id)).map((p) => [p.id, p.full_name]) },
      { name: 'starts_on', label: 'First day', type: 'date', required: true }, { name: 'ends_on', label: 'Last day', type: 'date', required: true },
    ], async (v) => { await api.post(`${T}/away`, v); reload(); }),
    drop: async ({ id }) => { await api.del(`${T}/away/${id}`); reload(); },
  });
}

/* -- repeating tasks -------------------------------------------------------- */

const EVERY = [['day', 'every day'], ['workday', 'Monday to Friday'], ['week', 'every week'], ['month', 'every month'], ['quarter', 'every three months'], ['year', 'every year']];

async function renderRepeats(host) {
  const [{ items }, c] = await Promise.all([api.get(`${T}/repeats`), taskChoices()]);
  const names = Object.fromEntries(c.people.map((p) => [p.id, p.full_name]));
  const teams = Object.fromEntries(c.teams.map((t) => [t.id, t.name]));
  show(host, html`${head('repeats')}${panel('Repeating tasks', html`<p class="muted">Each makes its task when the day comes, and gives it to the person or the team.</p>${table([
    ['Task', (r) => html`<strong>${r.title}</strong> ${r.is_active ? '' : pill('off')}`], ['How often', (r) => Object.fromEntries(EVERY)[r.every]],
    ['For', (r) => names[r.assignee_id] ?? teams[r.team_id]], ['Next', (r) => r.is_active && r.next_on],
    ['', (r) => html`<div class="inline-actions">${button('switch', r.is_active ? 'Stop' : 'Start', { id: r.id, is_active: !r.is_active })}${button('drop', 'Remove', { id: r.id })}</div>`],
  ], items, 'None yet.')}`, button('add', 'New repeating task', {}, 'primary'))}`, {
    add: () => ask('New repeating task', [
      { name: 'title', label: 'Task', required: true }, { name: 'description', label: 'Details', type: 'textarea' },
      { name: 'checks', label: 'Checklist, one on each line', type: 'textarea' },
      { name: 'every', label: 'How often', required: true, options: EVERY, value: 'week' },
      { name: 'first_on', label: 'First day', type: 'date', required: true, value: today() },
      { name: 'days_to_do', label: 'Days to do it', whole: true, required: true, value: 1 },
      { name: 'assignee_id', label: 'For', whole: true, options: c.people.map((p) => [p.id, p.full_name]) },
      { name: 'team_id', label: 'Or for a team', whole: true, options: c.teams.map((t) => [t.id, t.name]) },
      { name: 'estimate_hours', label: 'Hours it takes' }, { name: 'labels', label: 'Labels', hint: 'Separate with commas.' },
    ], async (v) => { await api.post(`${T}/repeats`, taskBody(v, { isNew: true })); reload(); }, 'Add'),
    switch: async ({ id, is_active }) => { await api.patch(`${T}/repeats/${id}`, { is_active }); reload(); },
    drop: async ({ id }) => {
      if (!window.confirm('Remove it? Tasks it made stay.')) return;
      await api.del(`${T}/repeats/${id}`);
      reload();
    },
  });
}

/* -- one task ------------------------------------------------------------------ */

const SAYS = {
  'task.created': 'made the task', 'task.updated': 'changed', 'task.check': 'ticked the checklist', 'task.people': 'changed who is on it',
  'task.waits': 'changed what it waits for', 'task.file_added': 'attached a file', 'task.file_removed': 'removed a file',
};

async function renderTask(host, id) {
  const url = `${T}/${id}`;
  const [t, c] = await Promise.all([api.get(url), taskChoices()]);
  const names = Object.fromEntries(c.people.map((p) => [p.id, p.full_name]));
  const change = t.standing === 'change';
  const work = change || t.standing === 'work';
  const open = !['completed', 'cancelled'].includes(t.state);
  const me = state.me.user_id;
  const follows = t.followers.includes(me);
  const list = (ids) => ids.map((x) => names[x]).filter(Boolean).join(', ');
  const mini = (rows, empty) => table([
    ['Task', taskLink], ['State', (x) => pill(x.state)], ['Who', (x) => names[x.assignee_id]], ['Due', (x) => x.due_at && date(x.due_at)],
  ], rows, empty);
  const send = async (method, path, body) => { await api[method](`${url}${path}`, body); reload(); };
  const finish = (to) => (t.acceptance_criteria && !t.completion_evidence
    ? ask(to === 'review' ? 'Send for checking' : 'Complete task', [
      { name: 'completion_evidence', label: `How this was met: ${t.acceptance_criteria}`, type: 'textarea', required: true },
    ], (v) => send('patch', '', { ...v, state: to }), to === 'review' ? 'Send' : 'Complete')
    : send('patch', '', { state: to }));
  const checks = t.reviewer_id && t.reviewer_id !== me;
  const steps = !work || !open ? '' : html`<div class="inline-actions">
    ${['backlog', 'ready'].includes(t.state) ? button('to', 'Start', { to: 'in_progress' }) : ''}
    ${t.state === 'blocked' ? button('to', 'Go on', { to: 'in_progress' }) : ''}
    ${t.state === 'in_progress' ? button('to', 'Blocked', { to: 'blocked' }) : ''}
    ${t.state === 'review' ? button('to', 'Send back', { to: 'in_progress' }) : ''}
    ${checks ? (t.state === 'review' ? '' : button('finish', 'Send for checking', { to: 'review' }, 'small primary')) : button('finish', 'Complete', { to: 'completed' }, 'small primary')}
    ${change ? button('edit', 'Edit') : ''}</div>`;
  show(host, html`${head()}
    ${t.parent ? html`<p class="muted">Part of ${taskLink(t.parent)}</p>` : ''}
    ${panel(html`${t.title} ${pill(t.state)} ${t.is_overdue ? pill('overdue') : ''} ${t.is_private ? html`<span class="pill neutral">private</span>` : ''}`, html`
      ${t.description ? html`<p class="pre">${t.description}</p>` : ''}
      ${facts([
        ['Assigned to', html`${names[t.assignee_id] ?? 'nobody yet'}${t.assigned_because ? html`<div class="muted">chosen by the platform: ${t.assigned_because}</div>` : ''}`],
        ['Team', c.teams.find((x) => x.id === t.team_id)?.name], ['Helping', list(t.helpers)], ['Following', list(t.followers)], ['Checked by', names[t.reviewer_id]],
        ['Project', t.project && html`<a href="#/projects/${String(t.project.id)}">${t.project.name}</a>`],
        ['Milestone', t.milestone && html`<a href="#/projects/milestones/${String(t.milestone.id)}">${t.milestone.title}</a>`],
        ['Priority', t.priority], ['Starts', t.starts_on], ['Due', t.due_at && date(t.due_at)],
        ['Hours', `${t.hours_spent} spent${t.estimate_hours ? ` of ${t.estimate_hours} estimated` : ''}`],
        ['Labels', t.labels.join(', ')], ['Asked by', t.created_by], ['Done when', t.acceptance_criteria], ['How it was met', t.completion_evidence],
      ])}
      ${change && open ? html`<div class="inline-actions">${t.assignee_id === me ? '' : button('take', 'Take it myself')}${button('best', 'Find the best person')}${button('people', 'Helpers and followers')}</div>` : ''}
      ${work ? '' : html`<p class="muted">You can read this task and write a comment.</p>`}`,
    html`${steps}${work && !open ? button('to', 'Open again', { to: 'ready' }) : ''}`)}
    ${panel('Checklist', t.checks.length ? html`<ul class="plain">${t.checks.map((x) => html`<li><label class="check"><input type="checkbox" data-check="${String(x.id)}" ${x.done_at ? html`checked` : ''} ${work && open ? '' : html`disabled`} />
        <span class="${x.done_at ? 'done-line' : ''}">${x.text}</span> <span class="muted">${x.done_by}</span></label>${change && open ? button('uncheck', 'Remove', { id: x.id }) : ''}</li>`)}</ul>` : html`<p class="empty">No lines.</p>`,
    work && open ? button('check', 'Add line') : '')}
    ${t.parent ? '' : panel('Parts', mini(t.parts, 'No parts.'), work && open ? button('part', 'Add part') : '')}
    ${panel('Order', html`${facts([
      ['Waits for', t.waits_for.length > 0 && t.waits_for.map((x) => html`<div>${taskLink(x)} ${pill(x.state)}</div>`)],
      ['Others wait for it', t.waited_for_by.length > 0 && t.waited_for_by.map((x) => html`<div>${taskLink(x)}</div>`)],
    ])}${t.waits_for.length + t.waited_for_by.length ? '' : html`<p class="empty">It waits for nothing.</p>`}`, change && open ? button('waits', 'Set what comes first') : '')}
    ${panel('Conversation', t.comments.length ? html`<ul class="plain">${t.comments.map((x) => html`<li><span class="muted">${x.author}, ${dateTime(x.at)}</span><div class="pre">${x.text}</div></li>`)}</ul>` : html`<p class="empty">Nothing said yet.</p>`,
      html`<div class="inline-actions">${me && t.assignee_id !== me ? button('follow', follows ? 'Stop following' : 'Follow') : ''}${button('say', 'Write', {}, 'small primary')}</div>`)}
    ${panel('Files', table([
      ['File', (x) => x.filename], ['Added', (x) => html`${dateTime(x.added_at)}<div class="muted">${x.added_by}</div>`],
      ['', (x) => html`<div class="inline-actions">${button('get', 'Download', { id: x.id, name: x.filename })}${change ? button('unfile', 'Remove', { id: x.id }) : ''}</div>`],
    ], t.files, 'No files.'), work ? button('file', 'Attach file') : '')}
    ${panel('Hours', table([
      ['Day', (x) => x.on], ['Who', (x) => names[x.user_id]], ['Hours', (x) => x.hours, 'num'], ['Note', (x) => x.note],
      ['', (x) => (x.user_id === me ? button('untime', 'Remove', { id: x.id }) : '')],
    ], t.time, 'No hours entered.'), work && me ? button('time', 'Enter hours') : '')}
    ${panel('History', html`<ul class="plain">${t.history.map((e) => html`<li><span class="muted">${dateTime(e.at)}</span> ${e.by} ${SAYS[e.action] ?? e.action}${e.action === 'task.updated' ? html` ${Object.entries(e.changes ?? {}).filter(([k]) => !['assigned_because', 'description'].includes(k)).map(([k, v]) => `${words(k.replace(/_id$/, ''))} to ${(k === 'assignee_id' || k === 'reviewer_id' ? names[v.to] : v.to) ?? 'nothing'}`).join(', ')}` : ''}</li>`)}</ul>`)}`, {
    to: ({ to }) => send('patch', '', { state: to }),
    finish: ({ to }) => finish(to),
    edit: () => ask('Edit task', [...taskFields(c, t), { name: 'state', label: 'State', required: true, value: t.state, options: STATES }],
      async (v) => { await api.patch(url, taskBody(v)); reload(); }),
    take: () => send('patch', '', { assignee_id: me }),
    best: async () => {
      const { items } = await api.get(`${url}/suggestions`);
      if (!items.length) throw new Error('Nobody suitable is there in that time');
      ask('Who could take it', [{ name: 'assignee_id', label: 'Best first', whole: true, required: true, value: items[0].user_id,
        options: items.map((x) => [x.user_id, `${x.full_name}: ${x.why}${x.has_room ? '' : ' (full)'}`]) }], (v) => send('patch', '', v), 'Assign');
    },
    people: () => ask('Helpers and followers', [
      { name: 'helpers', label: 'Help with the work', type: 'checks', value: t.helpers, options: c.people.map((p) => [p.id, p.full_name]) },
      { name: 'followers', label: 'Only follow it', type: 'checks', value: t.followers, options: c.people.map((p) => [p.id, p.full_name]) },
    ], (v) => send('put', '/people', v)),
    check: () => ask('Add line', [{ name: 'text', label: 'What has to be done', required: true }], (v) => send('post', '/checks', v), 'Add'),
    uncheck: ({ id: x }) => send('del', `/checks/${x}`),
    part: () => newTask({ parent_id: t.id }),
    waits: async () => {
      const { items } = await api.get(T, { project_id: t.project_id, limit: 200 });
      const held = t.waits_for.map((x) => x.id);
      const all = [...t.waits_for, ...items.filter((x) => x.id !== t.id && !held.includes(x.id))];
      ask('What has to be finished first', [{ name: 'waits_for', label: 'Tasks', type: 'checks', value: held, options: all.map((x) => [x.id, x.title]) }], (v) => send('put', '/waits-for', v));
    },
    say: () => ask('Write', [
      { name: 'text', label: 'Comment', type: 'textarea', required: true },
      { name: 'tell', label: 'Tell also', type: 'checks', options: c.people.filter((p) => p.id !== me).map((p) => [p.id, p.full_name]) },
    ], (v) => send('post', '/comments', v), 'Send'),
    follow: () => send(follows ? 'del' : 'put', '/follow'),
    file: () => ask('Attach file', [{ name: 'file', label: 'File, up to 15 MB', type: 'file', required: true }], async ({ file }) => {
      await api.upload(`${url}/files`, file, { filename: file.name });
      reload();
    }, 'Attach'),
    get: ({ id: x, name }) => download(`${url}/files/${x}`, name),
    unfile: ({ id: x }) => send('del', `/files/${x}`),
    time: () => ask('Enter hours', [
      { name: 'on', label: 'Day', type: 'date', required: true, value: today() }, { name: 'hours', label: 'Hours', required: true }, { name: 'note', label: 'Note' },
    ], (v) => send('post', '/time', v)),
    untime: ({ id: x }) => send('del', `/time/${x}`),
  });
  for (const box of host.querySelectorAll('[data-check]')) {
    box.addEventListener('change', () => send('put', `/checks/${box.dataset.check}`, { done: box.checked }).catch((e) => { toast(e.message, 'bad'); reload(); }));
  }
}
