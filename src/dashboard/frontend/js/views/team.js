/* Who works with whom, what each team takes care of, and who is away. */

import { api } from '../api.js';
import { can, html, panel, show, table, words } from '../ui.js';

export async function renderTeam(host) {
  const [{ items }, away] = await Promise.all([api.get('/api/teams'), api.get('/api/tasks/away')]);
  const live = items.filter((t) => t.is_active);
  show(host, html`<h1>Teams</h1>
    ${can('admin.write') ? html`<p class="muted">Teams are made and changed under <a href="#/admin/teams">Admin</a>.</p>` : ''}
    ${live.length ? '' : html`<p class="empty">There are no teams yet.</p>`}
    <div class="grid cols-2">${live.map((t) => panel(t.name, html`${t.purpose ? html`<p>${t.purpose}</p>` : ''}
      ${t.takes.length ? html`<p class="muted">Takes work on ${t.takes.map(words).join(', ')}</p>` : ''}
      <ul class="plain">${t.members.map((m) => html`<li>${m.full_name}${m.id === t.lead_id ? ' (leads)' : ''}<span class="muted"> ${m.job_title}</span></li>`)}</ul>`,
    html`<a href="#/tasks/team/${String(t.id)}">Tasks</a>`))}</div>
    ${panel('Away', table([
      ['Who', (a) => a.full_name], ['From', (a) => a.starts_on], ['Until', (a) => a.ends_on],
    ], away.items, 'Nobody has days away entered.'), html`<a href="#/tasks/workload">Enter days</a>`)}`);
}
