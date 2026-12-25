/* What the pages with an AI helper share: where we stand, how far the work is, and autopilot. */

import { api } from './api.js';
import { toast } from './app.js';
import { ask, button, html, panel, raw, reload } from './ui.js';

/** A line of steps. `at` is the one to do now. */
export const stepBar = (names, at) => html`<ol class="stepbar">${names.map((name, i) => html`<li
    class="${i < at ? 'done' : i === at ? 'now' : ''}" ${raw(i === at ? 'aria-current="step"' : '')}>${name}</li>`)}</ol>`;

export const counted = (w) => (w.total ? `${w.step} (${w.done} of ${w.total})` : w.step);

export const noteList = (w) => (w.notes?.length ? html`<details><summary>${w.notes.length} left out or not finished, and why</summary>
  <ul>${w.notes.map((n) => html`<li>${n}</li>`)}</ul></details>` : '');

/** How far the work is, or how it ended if that is worth a word. */
export function progress(w, title, writer, working = w?.is_working) {
  if (!w) return '';
  if (!working) {
    const stuck = ['queued', 'running', 'stopping'].includes(w.state);
    const bad = stuck || w.state === 'failed';
    if (!bad && !w.notes?.length && !w.step.startsWith('Stopped')) return '';
    return html`<div class="banner ${bad ? 'bad' : 'info'}">${stuck ? 'The work stopped without finishing. Press it again; what was done is kept.' : w.step}${noteList(w)}</div>`;
  }
  return html`<div class="banner info working" role="status"><b>${title}</b>
    <div data-step>${counted(w)}</div><progress max="${String(w.total || 1)}" value="${String(w.done)}"></progress>
    <p>You can leave this page; the work goes on.</p>${writer ? button('stop', 'Stop') : ''}</div>`;
}

/** Ask how far the work is, and show the page again when it is done. `look` gives {work, working}. */
export function follow(host, look) {
  const box = host.querySelector('.working');
  let failures = 0;
  const again = async () => {
    if (!box.isConnected) return;
    try {
      const { work, working } = await look();
      if (!box.isConnected) return;
      if (!working) {
        reload();
        return;
      }
      box.querySelector('[data-step]').textContent = counted(work);
      const bar = box.querySelector('progress');
      bar.max = work.total || 1;
      bar.value = work.done;
      failures = 0;
    } catch {
      failures += 1;
    }
    if (failures < 20) setTimeout(again, 3000);
  };
  setTimeout(again, 2000);
}

export const followWork = (host, w) => w?.is_working && follow(host, async () => {
  const { work } = await api.get(`/api/fundraising/work/${w.id}`);
  return { work, working: work.is_working };
});

export const stopWork = (w) => async () => {
  await api.post(`/api/fundraising/work/${w.id}/stop`);
  reload();
};

/** What is there and what is missing, so nobody wonders why a result is thin. */
export function checklist(items, title) {
  const missing = items.filter((i) => !i.done);
  const line = (i) => html`<li class="${i.done ? 'done' : ''}">${i.link && !i.done ? html`<a href="${i.link}">${i.text}</a>` : i.text}</li>`;
  return html`<details class="ready" ${raw(missing.length ? 'open' : '')}><summary>${title}: ${items.length - missing.length} of ${items.length}</summary>
    <ul class="ticks">${items.map(line)}</ul></details>`;
}

export const aiMissing = (ai) => (ai.ready ? '' : html`<div class="banner warn"><b>AI is not connected.</b> ${ai.missing}
  <a href="#/studio">Add the key in Content studio</a></div>`);

export const aiUse = (ai) => (ai.ready ? html`<p class="hint">${ai.name} does the reading and writing. ${ai.used_percent}% of today's AI limit is used.</p>` : '');

/* -- searching ------------------------------------------------------------------------- */

export const searchFields = (brief, most, label) => [
  { name: 'who', label, required: true, value: brief.who },
  { name: 'places', label: 'Where?', required: true, value: brief.places ?? 'India', hint: 'A country or region. Several are fine: India, Singapore.' },
  { name: 'how_many', label: `How many, up to ${most}`, type: 'number', whole: true, required: true, value: brief.how_many ?? 10 },
];

export const siteFields = [
  { name: 'websites', label: 'Pages you already know, one on each line', type: 'textarea', hint: 'These are read first.' },
  { name: 'search', label: 'Let AI search the web for more', type: 'checkbox', value: true },
];

export const sitesOf = (text) => (text ?? '').split(/[\s,]+/).filter(Boolean);

/** The switch that repeats a search by itself. `fields` ask for it, `toBrief` makes the request. */
export function autopilot(plan, { url, fields, toBrief, what, last }) {
  const on = plan?.is_on;
  const markup = panel(html`Autopilot <span class="pill ${on ? 'ok' : 'neutral'}">${on ? 'on' : 'off'}</span>`, html`
    <p>${on ? html`Every ${String(plan.every_days)} days AI looks for <b>${plan.brief.who}</b> and ${what}.` : html`Let AI repeat the search by itself and ${what}. You get a notice with the result.`}
      It never writes to anybody and never submits anything.</p>
    ${on ? html`<p class="hint">Switched on by ${plan.switched_on_by}. ${plan.next_on ? `Next run about ${plan.next_on}.` : 'The first run is tonight.'}</p>` : ''}
    ${last?.length ? html`<details><summary>Earlier searches (${last.length})</summary><ul class="plain">${last.map((w) => html`<li>
      <span class="muted">${w.created_at?.slice(0, 10)}</span> ${w.brief.who ?? 'Read again'}: ${w.state === 'failed' ? w.step : html`${String((w.results.targets ?? w.results.programmes ?? []).length)} read, ${String(w.results.new ?? 0)} new`}</li>`)}</ul></details>` : ''}`,
  html`<div class="inline-actions">${button('autopilot', on ? 'Change' : 'Switch on', {}, on ? 'small' : 'primary')}${on ? button('autopilotOff', 'Switch off') : ''}</div>`);
  return {
    markup,
    actions: {
      autopilot: () => ask('Autopilot', [
        ...fields(plan?.brief),
        { name: 'every_days', label: 'Repeat every how many days?', type: 'number', whole: true, required: true, value: plan?.every_days ?? 7,
          hint: 'Each run uses AI and costs about as much as a search by hand.' },
      ], async (v) => {
        await api.put(url, { brief: toBrief(v), every_days: v.every_days, is_on: true });
        reload();
      }, 'Switch on'),
      autopilotOff: async () => {
        await api.put(url, { brief: asked(plan.brief), every_days: plan.every_days, is_on: false });
        reload();
      },
    },
  };
}

/** A stored search as a request again. */
function asked(b) {
  const { sender_name, topic, ask: question, prepare, ...rest } = b;
  return { ...rest, prepare: sender_name ? { sender_name, topic, ask: question } : prepare };
}

/* -- texts by section --------------------------------------------------------------------- */

const LEVELS = { blocking: 'Must fix', substantive: 'Should fix', minor: 'Small' };

/** Sections with who wrote them, what is wrong, and buttons to edit or let AI change one. */
export function sections(list, findings, may, ai) {
  return list.map((s) => {
    const mine = (findings ?? []).filter((f) => f.section === s.key);
    const limit = s.words ? `at most ${s.words} words` : s.characters ? `at most ${s.characters} characters` : '';
    return html`<section class="company"><div class="panel-head"><h3>${s.title}
        <span class="muted">${s.by === 'ai' ? 'written by AI' : `written by ${s.by}`}${limit ? `, ${limit}` : ''}</span></h3>
        <div class="inline-actions">${s.text ? button('copy', 'Copy', { key: s.key }) : ''}
          ${may ? html`${button('editSection', 'Edit', { key: s.key })}${ai ? button('changeSection', 'Change with AI', { key: s.key }) : ''}` : ''}</div></div>
      ${s.asks ? html`<details><summary>What belongs here</summary><p class="hint">${s.asks}</p></details>` : ''}
      <div class="prose">${marked(s.text)}</div>
      ${mine.length ? html`<ul class="findings">${mine.map((f) => html`<li class="${f.level}"><b>${LEVELS[f.level]}:</b> ${f.problem}
        ${f.quote ? html`<span class="muted">“${f.quote}”</span>` : ''} ${f.fix ? html`<span class="muted">${f.fix}</span>` : ''}</li>`)}</ul>` : ''}</section>`;
  });
}

/** The text with its open questions standing out. */
const marked = (text) => (text ? text.split(/(\[NEEDS INPUT:[^\]]*\])/).map((part) => (part.startsWith('[NEEDS INPUT:')
  ? html`<mark>${part.slice(13, -1).trim()}</mark>` : part)) : html`<p class="empty">Not written yet.</p>`);

/** `put(key, text)` saves a section, `write(body)` asks AI. */
export const sectionActions = (list, put, write) => ({
  copy: async ({ key }) => {
    await navigator.clipboard.writeText(list.find((s) => s.key === key).text);
    toast('Copied');
  },
  editSection: ({ key }) => {
    const s = list.find((x) => x.key === key);
    ask(s.title, [{ name: 'text', label: 'Text', type: 'textarea', value: s.text, hint: 'AI leaves your wording alone from now on. Empty the box to give this part back to AI.' }],
      (v) => put(key, v.text ?? null));
  },
  changeSection: ({ key }) => ask('Change this part with AI', [
    { name: 'instruction', label: 'What should change?', type: 'textarea', required: true, hint: 'You can also give facts here, for example: we are three people, two of them engineers.' },
  ], (v) => write({ only: key, instruction: v.instruction }), 'Write'),
});
