/* AI agents: what each may do, running one, and reading what came of it. */

import { api, dateTime } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, facts, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';
import { renderFinanceSkills } from './finance_skills.js';

const A = '/api/agents';
const TABS = ['agents', 'runs', 'to_review', 'finance_skills'];

export async function renderAgents(host, [tab = 'agents', id] = []) {
  const nav = html`<h1>AI agents</h1>${subtabs('agents', TABS, tab)}`;
  if (tab === 'finance_skills') await renderFinanceSkills(host, nav.toString());
  else if (tab === 'runs' && Number(id)) await renderRun(host, nav, id);
  else if (tab === 'runs') await renderRuns(host, nav, id ? { agent: id } : {});
  else if (tab === 'to_review') await renderRuns(host, nav, { to_review: true });
  else await renderList(host, nav);
}

async function renderList(host, nav) {
  const { items, model_ready: model } = await api.get(`${A}/registry`);
  show(host, html`${nav}
    <p class="muted">An agent works with your permissions and only with the tools listed beside it.
      None of them sends anything: messages are saved as drafts, and need approval like any other.</p>
    ${model ? '' : html`<div class="banner warn">No language model is set up, so agents that write use the platform's own text.
      ${can('settings.write') ? html`<a href="#/settings">Open Settings</a>` : ''}</div>`}
    ${[...new Set(items.map((a) => a.group))].map((group) => panel(group, table([
      ['Agent', (a) => html`<strong>${a.title}</strong><div class="muted">${a.what}</div>`],
      ['May', (a) => html`<details><summary>${`${a.tools.length} ${a.tools.length === 1 ? 'tool' : 'tools'}`}${a.tools.some((t) => t.writes) ? ', can save' : ', reads only'}</summary>
        <ul class="plain">${a.tools.map((t) => html`<li>${t.what}</li>`)}</ul>
        <div class="muted">Stops after ${String(a.seconds)} seconds${a.uses_model ? '. May use the language model' : ''}</div></details>`],
      ['', (a) => html`<div class="inline-actions">${a.can_run ? button('run', 'Run', { id: a.key }, 'small primary') : ''}
        <a href="#/agents/runs/${a.key}">Runs</a></div>`],
    ], items.filter((a) => a.group === group))))}`, {
    run: async ({ id }) => run(items.find((a) => a.key === id)),
  });
}

/** Ask what the agent should work on, with the real records to choose from. */
async function run(agent) {
  const fields = await Promise.all(agent.inputs.map(async (f) => {
    if (!f.pick) return { name: f.name, label: f.label, options: f.options.map((o) => [o, words(String(o))]), required: true, value: f.default, whole: typeof f.options[0] === 'number' };
    const { items } = await api.get(`${A}/choices/${f.pick}`);
    return { name: f.name, label: f.label, options: items.map((i) => [i.id, i.label]), required: true, whole: true,
      hint: items.length ? '' : 'There are none yet. Add one first.' };
  }));
  const start = async (inputs) => {
    const done = await api.post(`${A}/registry/${agent.key}/run`, { inputs });
    toast('Done');
    window.location.hash = `#/agents/runs/${done.id}`;
  };
  if (fields.length) ask(agent.title, fields, start, 'Run');
  else await start({});
}

async function renderRuns(host, nav, query) {
  const { items, total } = await api.get(`${A}/history`, { limit: 100, ...query });
  show(host, html`${nav}${panel(query.to_review ? 'Waiting to be read' : `Runs (${total})`, table([
    ['Agent', (r) => html`<a href="#/agents/runs/${String(r.id)}">${r.title}</a>`],
    ['When', (r) => `${dateTime(r.created_at)} UTC`], ['By', (r) => r.actor],
    ['Result', (r) => html`${pill(r.state)} ${r.needs_review ? pill('to review') : ''}<div class="muted">${r.error ?? r.result?.summary}</div>`],
  ], items, 'Nothing yet.'))}`);
}

/** A page or a screen that a line rests on. */
const source = (url) => (url?.startsWith('#/') ? html`<a href="${url}">open</a>`
  : /^https?:\/\//.test(url ?? '') ? html`<a href="${url}" target="_blank" rel="noopener noreferrer">source</a>` : '');

async function renderRun(host, nav, id) {
  const r = await api.get(`${A}/history/${id}`);
  const found = r.result ?? { lines: [], warnings: [] };
  const review = (approve) => ask(approve ? 'May be used' : 'Not to be used',
    [{ name: 'note', label: 'What did you check?', type: 'textarea', required: true }],
    async (v) => {
      await api.post(`${A}/history/${id}/review`, { approve, ...v });
      reload();
    });
  show(host, html`${nav}${panel(r.title, html`
    <p>${pill(r.state)} ${r.review_status !== 'draft' ? pill(r.review_status) : ''} ${r.error ?? found.summary}</p>
    ${found.warnings.length ? html`<div class="banner warn">${found.warnings.map((w) => html`<div>${w}</div>`)}</div>` : ''}
    ${found.text ? html`<h3>${found.subject ?? 'Text'}</h3><pre class="output">${found.text}</pre>
      <p class="muted">Written by ${found.written_by === 'template' ? "the platform's own text" : found.written_by}.
        ${found.message_id ? html`Saved as a draft: <a href="#/${r.area}/messages">open the messages</a>.` : ''}
        ${found.output_id ? html`Kept in <a href="#/marketing/outputs/${String(found.output_id)}">Marketing</a>.` : ''}</p>` : ''}
    ${r.needs_review && can('agents.approve') ? html`<div class="inline-actions">${button('yes', 'May be used', {}, 'primary')}${button('no', 'Not to be used')}</div>` : ''}
    ${found.lines.length ? table([
      ['Found', (l) => html`<span class="wrap">${l.text}</span>`],
      ['Checked', (l) => (l.checked === true ? pill('verified') : l.checked === false ? pill('unverified') : '')],
      ['', (l) => source(l.source)],
    ], found.lines) : ''}`)}
    ${panel('How it ran', facts([
      ['Asked by', r.actor], ['When', `${dateTime(r.created_at)} UTC`], ['Took', r.seconds !== null && `${r.seconds} s`],
      ['Attempts', String(r.attempts)], ['Tools used', (r.tools_used ?? []).map((t) => words(t)).join(', ')],
      ['Language model', r.model ?? 'none'], ['Tokens', r.tokens_in ? `${r.tokens_in} in, ${r.tokens_out} out` : null],
      ['Cost', r.cost ?? (r.tokens_in ? 'unknown: OPENAI_PRICE_IN and OPENAI_PRICE_OUT are not set' : null)],
    ]))}`, { yes: () => review(true), no: () => review(false) });
}
