/* Grants: discovered funding opportunities, ordered by what closes soonest. */

import { api, date, escapeHtml } from '../api.js';

const URGENCY_TONE = {
  critical: 'bad',
  urgent: 'warn',
  soon: 'neutral',
  comfortable: 'ok',
  rolling: 'ok',
  unknown: 'warn',
  expired: 'bad',
};

export async function renderGrants(host) {
  const opportunities = await api
    .get('/api/opportunities', { opportunity_type: 'grant', limit: 100 })
    .catch(() => ({ items: [] }));

  const items = opportunities.items ?? [];
  const withDeadlines = items.filter((o) => o.deadline);
  const soon = withDeadlines.filter((o) => daysUntil(o.deadline) <= 30).length;

  host.innerHTML = `
    <h1>Grants</h1>
    <p class="muted">
      Public funding opportunities found by the crawler. Discovery runs weekly;
      government portals publish on a slow cycle.
    </p>

    <div class="grid cols-3">
      <div class="metric">
        <div class="label">Recorded</div>
        <div class="value">${items.length}</div>
        <div class="sub">active grant opportunities</div>
      </div>
      <div class="metric">
        <div class="label">Closing within 30 days</div>
        <div class="value">${soon}</div>
        <div class="sub">needs attention first</div>
      </div>
      <div class="metric">
        <div class="label">No stated deadline</div>
        <div class="value">${items.length - withDeadlines.length}</div>
        <div class="sub">rolling or unread</div>
      </div>
    </div>

    ${
      items.length
        ? listPanel(items)
        : `<div class="panel">
             <h2 style="margin-top:0">Nothing discovered yet</h2>
             <p class="muted">
               Run discovery with <code>deeptech discover-grants</code>, or wait
               for the weekly scheduled crawl. Discovery honours robots.txt and
               is rate-limited per host, so a full pass is not instant.
             </p>
           </div>`
    }
  `;
}

function listPanel(items) {
  // Closing soonest first: a perfect match that closed yesterday is worth
  // nothing, and an adequate one closing in ten days is worth acting on today.
  const sorted = [...items].sort((a, b) => {
    const left = a.deadline ? daysUntil(a.deadline) : 9999;
    const right = b.deadline ? daysUntil(b.deadline) : 9999;
    return left - right;
  });

  const rows = sorted
    .map((o) => {
      const days = o.deadline ? daysUntil(o.deadline) : null;
      const urgency = classify(days, o.deadline);
      return `
        <tr>
          <td>
            <strong>${escapeHtml(o.name ?? '')}</strong>
            ${
              o.website
                ? `<div><a href="${escapeHtml(o.website)}" target="_blank"
                      rel="noopener noreferrer" class="muted"
                      style="font-size:13px">Open portal page</a></div>`
                : ''
            }
          </td>
          <td class="muted">${escapeHtml(o.country ?? '—')}</td>
          <td class="num">${o.funding ? escapeHtml(String(o.funding)) : '—'}</td>
          <td>
            <span class="pill ${URGENCY_TONE[urgency] ?? 'neutral'}">${urgency}</span>
            <div class="muted" style="font-size:12px">${escapeHtml(
              date(o.deadline),
            )}</div>
          </td>
          <td class="num">${o.score ? escapeHtml(String(o.score)) : '—'}</td>
        </tr>`;
    })
    .join('');

  return `
    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">Opportunities</h2>
        <span class="muted">closing soonest first</span>
      </div>
      <table>
        <thead>
          <tr><th>Grant</th><th>Country</th><th class="num">Funding</th>
              <th>Deadline</th><th class="num">Score</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="hint">
        A grant with no stated deadline is shown as "unknown", not as having
        plenty of time. Open the portal page before planning work around it.
      </p>
    </div>`;
}

function daysUntil(deadline) {
  const target = new Date(String(deadline).slice(0, 10));
  const today = new Date();
  return Math.round((target - today) / 86400000);
}

function classify(days, deadline) {
  if (!deadline) return 'unknown';
  if (days < 0) return 'expired';
  if (days <= 7) return 'critical';
  if (days <= 21) return 'urgent';
  if (days <= 60) return 'soon';
  return 'comfortable';
}
