/* Automation centre: what runs by itself, when, and what happened. */

import { api, dateTime } from '../api.js';
import { toast } from '../app.js';
import { renderHistory, renderRecipes, renderRules } from './workflows.js';
import { ask, button, can, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';

const A = '/api/automations';
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];

/** What a job reported, as "sent: 3, failed: 0". */
const told = (result) => Object.entries(result ?? {}).map(([k, v]) => {
  const value = Array.isArray(v) ? v.join(', ') || 'none'
    : v && typeof v === 'object' ? Object.entries(v).map(([a, b]) => `${words(a)} ${b}`).join(', ') || 'none'
      : v === true ? 'yes' : v === false ? 'no' : v;
  return k === 'reason' ? value : `${words(k)}: ${value}`;
}).join('; ');

const outcome = (r) => html`${pill(r.state)} ${r.is_dry ? pill('rehearsal') : ''}
  <div class="muted pre">${r.error ?? told(r.result)}</div>${r.closed_note ? html`<div class="muted">${r.closed_by}: ${r.closed_note}</div>` : ''}`;

const RUNS = [
  ['Job', (r) => r.title], ['Started', (r) => `${dateTime(r.started_at ?? r.queued_at)} UTC`],
  ['By', (r) => html`${r.requested_by}${r.attempt > 1 ? html`<div class="muted">attempt ${String(r.attempt)}</div>` : ''}`],
  ['Took', (r) => r.seconds !== null && `${r.seconds} s`, 'num'], ['Result', outcome],
];

export async function renderAutomations(host, [tab = 'jobs', job] = []) {
  const nav = html`<h1>Automation centre</h1>${subtabs('automations', ['jobs', ...(can('settings.read') ? ['recipes', 'rules', 'answered'] : []), 'history', 'problems'], tab)}`;
  if (tab === 'recipes') return renderRecipes(host, nav);
  if (tab === 'rules') return renderRules(host, nav);
  if (tab === 'answered') return renderHistory(host, nav);
  if (tab === 'history') await renderRuns(host, nav, job ? { job } : {});
  else if (tab === 'problems') await renderRuns(host, nav, { state: 'gave_up' });
  else await renderJobs(host, nav);
  return undefined;
}

async function start(path, body) {
  const run = await api.post(path, body);
  toast(run.worker_reached ? 'Started. The result appears in the history.' : 'Queued. The worker cannot be reached now, and will pick it up when it is back.',
    run.worker_reached ? 'ok' : 'bad');
  window.location.hash = `#/automations/history/${run.job}`;
}

async function renderJobs(host, nav) {
  const { items, last_day: day, problems, time_zone: zone } = await api.get(A);
  const admin = can('settings.write');
  const total = Object.values(day).reduce((a, b) => a + b, 0);
  show(host, html`${nav}
    ${problems ? html`<div class="banner bad">${String(problems)} ${problems === 1 ? 'run' : 'runs'} gave up and ${problems === 1 ? 'waits' : 'wait'} for a person. <a href="#/automations/problems">See problems</a></div>` : ''}
    <p class="muted">Last 24 hours: ${total ? Object.entries(day).map(([k, n]) => `${n} ${words(k)}`).join(', ') : 'nothing has run'}. Times are in ${zone}.</p>
    ${table([
      ['Job', (j) => html`<strong>${j.title}</strong><div class="muted">${j.what}</div>${j.approval ? html`<div class="muted">${j.approval}</div>` : ''}`],
      ['When', (j) => html`${j.is_enabled ? j.schedule_words : pill('off')}<div class="muted">${j.next_at && `next ${dateTime(j.next_at)} UTC`}</div>`],
      ['Last run', (j) => (j.last_run ? html`${dateTime(j.last_run.finished_at ?? j.last_run.queued_at)} UTC ${outcome(j.last_run)}` : html`<span class="muted">not yet</span>`)],
      ['', (j) => html`<div class="inline-actions">${j.can_run ? button('run', 'Run now', { id: j.key }) : ''}
        ${j.can_run && j.can_rehearse ? button('dry', 'Rehearse', { id: j.key }) : ''}
        ${admin ? html`${button('toggle', j.is_enabled ? 'Switch off' : 'Switch on', { id: j.key })}${button('when', 'Schedule', { id: j.key })}` : ''}
        <a href="#/automations/history/${j.key}">History</a></div>`],
    ], items)}`, {
    run: async ({ id }) => {
      const j = items.find((x) => x.key === String(id));
      if (window.confirm(`Run "${j.title}" now?\n\n${j.what}`)) await start(`${A}/${id}/run`, {});
    },
    dry: ({ id }) => start(`${A}/${id}/run`, { dry_run: true }),
    toggle: async ({ id }) => {
      const j = items.find((x) => x.key === String(id));
      if (j.is_enabled && !window.confirm(`Switch off "${j.title}"?`)) return;
      await api.patch(`${A}/${id}`, { is_enabled: !j.is_enabled });
      reload();
    },
    when: ({ id }) => {
      const j = items.find((x) => x.key === String(id));
      ask(`When should "${j.title}" run?`, [
        { name: 'how', label: 'How often', required: true, options: [['usual', 'The usual schedule'], ['15', 'Every 15 minutes'], ['30', 'Every 30 minutes'], ['hour', 'Every hour'], ['day', 'Every day'], ['week', 'Every week']] },
        { name: 'at', label: `Time, in ${zone}`, type: 'time', value: '09:00', hint: 'For every day and every week.' },
        { name: 'day', label: 'Weekday', options: DAYS.map((d, i) => [i, d]), value: 1, hint: 'For every week.' },
      ], async ({ how, at = '09:00', day: on = 1 }) => {
        const [hour, minute] = at.split(':').map(Number);
        const schedule = { usual: null, 15: '*/15 * * * *', 30: '*/30 * * * *', hour: '0 * * * *', day: `${minute} ${hour} * * *`, week: `${minute} ${hour} * * ${on}` }[how];
        await api.patch(`${A}/${id}`, { schedule });
        reload();
      });
    },
  });
}

async function renderRuns(host, nav, filter) {
  const { items, total } = await api.get(`${A}/runs`, { ...filter, limit: 100 });
  const problems = filter.state === 'gave_up';
  show(host, html`${nav}
    ${panel(problems ? 'Gave up, and waiting for a person' : `Runs${filter.job ? `: ${items[0]?.title ?? filter.job}` : ''}`,
    table([...RUNS, ...(problems ? [['', (r) => html`<div class="inline-actions">${button('again', 'Try again', { id: r.id })}${button('close', 'Close', { id: r.id })}</div>`]] : [])],
      items, problems ? 'No problems.' : 'Nothing has run yet.'), problems ? '' : button('refresh', 'Refresh'))}
    ${total > items.length ? html`<p class="hint">The newest ${String(items.length)} of ${String(total)}.</p>` : ''}`, {
    refresh: () => reload(),
    again: ({ id }) => start(`${A}/runs/${id}/again`),
    close: ({ id }) => ask('Close this problem', [{ name: 'note', label: 'What was done about it?', type: 'textarea', required: true }],
      async (v) => {
        await api.post(`${A}/runs/${id}/close`, v);
        reload();
      }),
  });
}
