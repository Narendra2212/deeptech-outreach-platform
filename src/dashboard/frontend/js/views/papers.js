/* Papers written ahead of time from the records. A person finishes and uses them. */

import { api, dateTime } from '../api.js';
import { toast } from '../app.js';
import { ask, button, html, panel, pill, reload, show, table } from '../ui.js';

const P = '/api/papers';

export async function renderPapers(host, [id] = []) {
  if (Number(id)) await renderPaper(host, id);
  else await renderList(host);
}

async function renderList(host) {
  const { items, kinds } = await api.get(P);
  show(host, html`<h1>Prepared papers</h1>
    <p class="muted">Written every month from the records, without a language model. Read, finish and use them yourself: none is sent. Once you edit a paper, it is never written over.</p>
    ${panel('Papers', table([
      ['Paper', (p) => html`<a href="#/papers/${String(p.id)}">${p.title}</a><div class="muted">${p.label}</div>`],
      ['Period', (p) => `${p.starts_on} to ${p.ends_on}`], ['State', (p) => pill(p.state)],
      ['To check', (p) => (p.gaps.length ? String(p.gaps.length) : ''), 'num'], ['Figures read', (p) => `${dateTime(p.as_of)} UTC`],
    ], items, 'Nothing prepared yet. They are written every morning, or prepare one below.'))}
    ${panel('What can be prepared', table([
      ['Paper', (k) => html`<strong>${k.label}</strong><div class="muted">${k.what}</div>`],
      ['', (k) => k.may_prepare && button('now', 'Prepare now', { key: k.key })],
    ], kinds, 'None for your role.'))}`, {
    now: async ({ key }) => {
      const done = await api.post(`${P}/prepare/${key}`);
      toast(done.new + done.refreshed ? 'Read from the records' : done.kept ? 'Somebody edited it, so it was left alone' : 'There is nothing to write about yet');
      reload();
    },
  });
}

async function renderPaper(host, id) {
  const url = `${P}/${id}`;
  const p = await api.get(url);
  const open = ['new', 'edited'].includes(p.state);
  const move = async (state, done) => { await api.patch(url, { state }); toast(done); reload(); };
  show(host, html`<h1>Prepared papers</h1><nav class="subtabs"><a href="#/papers">All papers</a>${p.link ? html`<a href="${p.link}">Its records</a>` : ''}</nav>
    ${p.gaps.length ? panel('Check before using it', html`<ul class="gaps">${p.gaps.map((g) => html`<li>${g}</li>`)}</ul>`) : ''}
    ${panel(html`${p.title} ${pill(p.state)}`, html`<pre class="paper">${p.body}</pre>
      <p class="hint">Figures read ${dateTime(p.as_of)} UTC.${p.updated_by ? ` Last changed by ${p.updated_by}.` : ''}</p>`,
    html`<div class="inline-actions">${button('copy', 'Copy')}${button('save', 'Download')}
      ${p.may_change ? (open ? html`${button('edit', 'Edit')}${button('used', 'I used it', {}, 'small primary')}${button('drop', 'Not needed')}` : button('again', 'Open again')) : ''}</div>`)}`, {
    copy: async () => { await navigator.clipboard.writeText(p.body); toast('Copied'); },
    save: () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([p.body], { type: 'text/markdown' }));
      a.download = `${p.kind}-${p.starts_on}.md`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
    },
    edit: () => ask('Edit', [{ name: 'body', label: 'Text', type: 'textarea', required: true, value: p.body }], async (v) => { await api.patch(url, v); reload(); }),
    used: () => move('used', 'Kept as used'),
    drop: () => move('dismissed', 'Set aside'),
    again: () => move('edited', 'Open again'),
  });
}
