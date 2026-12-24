/* Workflow rules: when this happens, hand out that work.
   A rule creates tasks and tells people. It cannot send, pay or approve. */

import { api, dateTime } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, html, panel, people, pill, reload, show, table } from '../ui.js';

const W = '/api/workflows';
const when = (r) => (r.days ? `${r.when}, ${Math.abs(r.days)} days ${r.days < 0 ? 'before' : 'after'}` : r.when);
const days = (n) => (n ? ` (${n} ${n === 1 ? 'day' : 'days'})` : '');
const steps = (r) => html`<ul class="gaps">${r.steps.map((s) => html`<li>${s.title}${days(s.after_days)}</li>`)}</ul>${r.tell ? html`<div class="muted">Everyone who may see it is told.</div>` : ''}`;

function onlyIf(rule, triggers) {
  const facts = Object.fromEntries((triggers.find((t) => t.key === rule.trigger)?.facts ?? []).map((f) => [f.key, f]));
  return rule.conditions.map((c) => html`<div class="muted">only if ${facts[c.field]?.label.toLowerCase() ?? c.field} ${facts[c.field]?.ops[c.op] ?? c.op} ${c.value.replaceAll('_', ' ')}</div>`);
}

export async function renderRecipes(host, nav) {
  const { recipes, modules, triggers } = await api.get(W);
  const writer = can('settings.write');
  show(host, html`${nav}<p class="muted">Ready checklists for each part of the company. Switch on the ones you want. A rule creates tasks and tells people. It cannot send, pay, sign or approve anything.</p>
    ${Object.entries(modules).map(([key, name]) => panel(name, table([
      ['Recipe', (r) => html`<strong>${r.name}</strong><div class="muted">${r.why}</div>`], ['When', (r) => html`${when(r)}${onlyIf(r, triggers)}`], ['Tasks', steps],
      ['', (r) => (r.in_use ? pill('on') : writer && button('use', 'Switch on', { id: r.key }))],
    ], recipes.filter((r) => r.module === key))))}
    ${writer ? button('all', 'Switch on every recipe', {}, 'primary') : ''}`, {
    use: async ({ id }) => {
      const team = await people();
      ask(`Switch on “${recipes.find((r) => r.key === String(id)).name}”`, [
        { name: 'person_id', label: 'Who gets the tasks when nobody looks after the record', whole: true, options: team, required: true },
      ], async (v) => { await api.post(`${W}/recipes/${id}`, v); toast('Switched on. It follows what happens from now.'); reload(); }, 'Switch on');
    },
    all: async () => {
      const team = await people();
      ask('Switch on every recipe', [
        { name: 'person_id', label: 'Who gets the tasks when nobody looks after the record', whole: true, options: team, required: true, hint: 'This person must be allowed to see everything the recipes are about, such as a founder.' },
      ], async (v) => {
        for (const r of recipes.filter((x) => !x.in_use)) await api.post(`${W}/recipes/${r.key}`, v);
        toast('Every recipe is on');
        reload();
      }, 'Switch on');
    },
  });
}

/** "Call the vendor +3" is a task due in three days. */
const read = (lines) => (lines ?? '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
  const [, title, after] = l.match(/^(.*?)(?:\s*\+(\d+))?$/);
  return { title, after_days: Number(after ?? 0) };
});
const written = (list) => list.map((s) => (s.after_days ? `${s.title} +${s.after_days}` : s.title)).join('\n');

async function edit(rule, trigger) {
  const [team, teams] = await Promise.all([people(), api.get('/api/teams')]);
  const c = rule?.conditions[0];
  ask(rule ? 'Change the rule' : trigger.label, [
    { name: 'name', label: 'Name', required: true, value: rule?.name },
    ...(trigger.is_date ? [{ name: 'days', label: 'Days after that date', whole: true, required: true, value: rule?.days ?? -7, hint: 'Use a minus for days before it: -7 is a week before.' }] : []),
    ...(trigger.facts.length ? [
      { name: 'field', label: 'Only if', value: c?.field, options: trigger.facts.map((f) => [f.key, f.label]) },
      { name: 'op', label: 'Compared how', value: c?.op, options: [...new Map(trigger.facts.flatMap((f) => Object.entries(f.ops))).entries()] },
      { name: 'value', label: 'With', value: c?.value, hint: trigger.facts.filter((f) => f.choices.length).map((f) => `${f.label}: ${f.choices.join(', ')}`).join('. ') },
    ] : []),
    { name: 'steps', label: 'Tasks, one on each line', type: 'textarea', value: rule && written(rule.steps), hint: 'End a line with +3 to make it due in three days.' },
    { name: 'to_owner', label: 'Give them to whoever looks after the record', type: 'checkbox', value: rule?.to_owner ?? true },
    { name: 'person_id', label: 'Otherwise to', whole: true, value: rule?.person_id, clear: true, options: team },
    { name: 'team_id', label: 'Or to a team, whoever has room', whole: true, value: rule?.team_id, clear: true, options: teams.items.filter((t) => t.is_active).map((t) => [t.id, t.name]) },
    { name: 'tell', label: 'Also tell everyone who may see it', type: 'checkbox', value: rule?.tell },
  ], async ({ field, op, value, steps: list, ...v }) => {
    if ([field, op, value].filter(Boolean).length % 3) throw new Error('Fill in all three parts of “only if”, or none');
    // The form shows one condition. Others the rule holds are kept.
    const body = { ...v, steps: read(list), conditions: [...(field ? [{ field, op, value }] : []), ...(rule?.conditions.slice(1) ?? [])] };
    if (rule) await api.patch(`${W}/${rule.id}`, body);
    else {
      const { items } = await api.post(`${W}/preview`, { ...body, trigger: trigger.key });
      await api.post(W, { ...body, trigger: trigger.key });
      toast(items.length ? `Saved. ${trigger.is_date ? 'It answers now' : 'In the last 30 days it would have answered'} ${items.length} times.` : 'Saved. It follows what happens from now.');
    }
    reload();
  });
}

export async function renderRules(host, nav) {
  const { items, triggers, modules } = await api.get(W);
  const writer = can('settings.write');
  const find = (id) => items.find((r) => r.id === id);
  show(host, html`${nav}${panel('Rules', table([
    ['Rule', (r) => html`<strong>${r.name}</strong> ${r.is_enabled ? '' : pill('off')}<div class="muted">${modules[r.module]}</div>`],
    ['When', (r) => html`${when(r)}${onlyIf(r, triggers)}`], ['Tasks', steps], ['Answered', (r) => html`<a href="#/automations/answered">${String(r.answered)}</a>`, 'num'],
    ['', (r) => writer && html`<div class="inline-actions">${button('switch', r.is_enabled ? 'Switch off' : 'Switch on', { id: r.id })}${button('edit', 'Edit', { id: r.id })}${button('drop', 'Remove', { id: r.id })}</div>`],
  ], items, 'No rules yet. Start with the ready recipes.'), writer ? button('add', 'Make a rule', {}, 'primary') : '')}`, {
    add: () => ask('Make a rule', [{ name: 'trigger', label: 'When', required: true, options: triggers.map((t) => [t.key, `${modules[t.module]}: ${t.label.toLowerCase()}`]) }],
      async ({ trigger }) => edit(null, triggers.find((t) => t.key === trigger)), 'Next'),
    edit: ({ id }) => edit(find(id), triggers.find((t) => t.key === find(id).trigger)),
    switch: async ({ id }) => { await api.post(`${W}/${id}/switch`, { is_enabled: !find(id).is_enabled }); reload(); },
    drop: async ({ id }) => {
      if (!window.confirm(`Remove “${find(id).name}”? Tasks it made stay.`)) return;
      await api.del(`${W}/${id}`);
      reload();
    },
  });
}

export async function renderHistory(host, nav) {
  const { items, total } = await api.get(`${W}/runs`, { limit: 100 });
  show(host, html`${nav}${panel(`What the rules did (${total})`, table([
    ['When', (r) => `${dateTime(r.at)} UTC`], ['Rule', (r) => r.rule], ['About', (r) => html`<a href="${r.link}">${r.record}</a>`], ['Result', (r) => r.result],
  ], items, 'Nothing yet.'))}`);
}
