/* Overview: what needs attention, with a link to the records behind each figure. */

import { api, dateTime } from '../api.js';
import { state } from '../app.js';
import { can, html, show, table } from '../ui.js';

export async function renderOverview(host) {
  const [front, erp] = await Promise.all([
    api.get('/api/overview'),
    api.get('/api/erp/status').catch((error) => ({ connected: false, detail: error.message })),
  ]);
  const late = erp.connected ? await api.get('/api/erp/overdue').catch(() => null) : null;
  const missing = (state.readiness?.features ?? []).filter((f) => !f.ready);

  show(
    host,
    html`<h1>Overview</h1>
      <p class="muted">As of ${dateTime(front.as_of)} UTC</p>
      <div class="grid cols-3">${front.tiles.map(
        (t) => html`<a class="metric ${t.alert ? 'alert' : ''}" href="${t.link}">
          <div class="label">${t.label}</div><div class="value">${String(t.value)}</div>
          <div class="sub">${t.sub}</div></a>`,
      )}</div>
      <div class="panel spaced"><h2>Overdue in ERPNext</h2>
        ${late
          ? table(
              [
                ['Type', (r) => r.type],
                ['Document', (r) => html`<a href="#/erp/${r.type}/${r.name}">${r.subject ?? r.name}</a>`],
                ['Due', (r) => r.due],
              ],
              Object.entries(late).flatMap(([type, rows]) =>
                rows.map((r) => ({
                  ...r, type,
                  due: r.exp_end_date ?? r.expected_end_date ?? r.schedule_date ?? r.due_date,
                }))),
              'Nothing is overdue.',
            )
          : html`<p class="empty">${erp.detail ?? 'ERPNext did not answer.'}</p>`}</div>
      ${missing.length && can('settings.write')
        ? html`<div class="banner warn">Not set up yet: ${missing.map((f) => f.label).join(', ')}.
            <a href="#/settings">Open Settings</a></div>`
        : ''}`,
  );
}
