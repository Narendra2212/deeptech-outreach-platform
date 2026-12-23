/* The weekly company report: prepared from the records, reviewed by management. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, html, panel, pill, reload, show, table } from '../ui.js';

const R = '/api/reports/weekly';

export async function renderWeekly(host, [id] = []) {
  if (Number(id)) await renderReport(host, id);
  else await renderList(host);
}

const state = (r) => pill(r.reviewed_at ? 'reviewed' : 'to review');
const open = (report) => {
  const address = `#/weekly/${report.id}`;
  if (window.location.hash === address) reload();
  else window.location.hash = address;
};

async function renderList(host) {
  const { items, current_week: week } = await api.get(R);
  const missing = !items.some((r) => r.week_start === week.week_start);
  show(host, html`<h1>Weekly report</h1>${panel('Reports', table([
    ['Week', (r) => html`<a href="#/weekly/${String(r.id)}">${r.week_start} to ${r.week_end}</a>`],
    ['State', state], ['Figures read', (r) => `${dateTime(r.as_of)} UTC`],
    ['Reviewed by', (r) => r.reviewed_by],
  ], items, 'No reports yet.'), missing && can('reports.write')
    ? button('prepare', `Prepare ${week.week_start} to ${week.week_end}`, {}, 'primary') : '')}
    <p class="hint">Prepared every Monday morning for the week before. You see the sections your role covers.</p>`, {
    prepare: async () => open(await api.post(`${R}/prepare`)),
  });
}

const shown = (figure, value) => (figure.kind === 'money' ? money(value, figure.currency) : value);

const figures = (rows) => html`<dl class="figures">${rows.map((f) => html`<div class="${f.alert ? 'alert' : ''}">
  <dt>${f.label}</dt><dd>${shown(f, f.value)}
  ${f.was !== null && f.was !== undefined && f.was !== f.value
    ? html`<span class="muted was">was ${shown(f, f.was)}</span>` : ''}</dd></div>`)}</dl>`;

const entries = (section) => html`<ul class="plain">${section.items.map((i) => html`<li class="${i.alert ? 'alert' : ''}">
  ${i.link ? html`<a href="${i.link}">${i.text}</a>` : html`<span>${i.text}</span>`}
  <span class="muted">${i.detail}</span></li>`)}</ul>
  ${section.more ? html`<p class="muted">And ${String(section.more)} more.</p>` : ''}`;

const remarks = (comments) => (comments.length ? html`<h3>Comments</h3><ul class="plain">${comments.map((c) => html`<li>
  <span class="muted">${dateTime(c.created_at)} · ${c.author}${c.on_earlier_figures ? ' · about earlier figures' : ''}</span>
  <div class="pre">${c.text}</div></li>`)}</ul>` : '');

async function renderReport(host, id) {
  const r = await api.get(`${R}/${id}`);
  const writer = can('reports.write');
  const about = (key) => r.comments.filter((c) => c.section === key);
  const comment = (key) => (writer ? button('comment', 'Comment', { section: key }) : '');
  const empty = (s) => !s.figures.length && !s.items.length && !s.gaps.length;

  show(host, html`<p><a href="#/weekly">All weekly reports</a></p>
    <h1>Week of ${r.week_start} to ${r.week_end} ${state(r)}</h1>
    <p class="muted">Balances and open work are as of ${dateTime(r.as_of)} UTC. Prepared by ${r.prepared_by}.
      ${r.reviewed_at ? `Reviewed by ${r.reviewed_by}, ${dateTime(r.reviewed_at)} UTC.` : ''}</p>
    ${r.review_note ? html`<div class="banner">${r.review_note}</div>` : ''}
    <div class="inline-actions">
      ${!r.reviewed_at && can('reports.approve') ? button('review', 'Mark reviewed', {}, 'primary') : ''}
      ${r.can_refresh ? button('refresh', 'Read the figures again') : ''}${comment(null)}${button('print', 'Print')}</div>
    <div class="spaced"></div>
    ${about(null).length ? panel('About the whole report', remarks(about(null))) : ''}
    ${r.sections.map((s) => panel(s.title, html`
      ${s.gaps.map((g) => html`<div class="banner warn">Missing: ${g}</div>`)}
      ${s.figures.length ? figures(s.figures) : ''}${s.items.length ? entries(s) : ''}
      ${empty(s) ? html`<p class="empty">${s.key === 'decisions' ? 'Nothing is waiting for you to decide.' : 'Nothing to report.'}</p>` : ''}
      ${s.notes.map((n) => html`<p class="hint">${n}</p>`)}${remarks(about(s.key))}`, comment(s.key)))}`, {
    print: () => window.print(),
    refresh: async () => {
      await api.post(`${R}/prepare`);
      toast('Figures read again');
      reload();
    },
    comment: ({ section }) => ask(section ? `Comment on ${r.sections.find((s) => s.key === section).title}` : 'Comment on the whole report', [
      { name: 'text', label: 'Comment', type: 'textarea', required: true,
        hint: section ? 'Everyone who can read this section is told.' : 'Everyone who can open the report is told.' },
    ], async (v) => {
      await api.post(`${R}/${id}/comments`, { ...v, section });
      reload();
    }, 'Add'),
    review: () => ask('Mark reviewed', [
      { name: 'note', label: 'What was decided', type: 'textarea', hint: 'The figures cannot change afterwards.' },
    ], async (v) => {
      await api.post(`${R}/${id}/review`, { ...v, as_of: r.as_of });
      reload();
    }, 'Mark reviewed'),
  });
}
