/* Overview: what needs attention, and what the platform cannot yet do. */

import { api, escapeHtml } from '../api.js';

export async function renderOverview(host) {
  const [readiness, skills, runs] = await Promise.all([
    api.get('/api/settings/readiness').catch(() => null),
    api.get('/api/skills').catch(() => ({ total: 0 })),
    api.get('/api/agents/runs', { limit: 5 }).catch(() => ({ items: [] })),
  ]);

  const unconfigured = (readiness?.features ?? []).filter((f) => !f.ready);

  host.innerHTML = `
    <h1>Overview</h1>
    <p class="muted">Aerora Dynamics Private Limited — fundraising, grants and CFO platform.</p>

    ${
      unconfigured.length
        ? `<div class="banner warn">
             <strong>${unconfigured.length} feature${
               unconfigured.length === 1 ? '' : 's'
             } not yet configured.</strong>
             <div>${unconfigured
               .map((f) => escapeHtml(f.label))
               .join(', ')} — add credentials in
               <a href="#/settings">Settings</a>.</div>
           </div>`
        : '<div class="banner info">All features have the credentials they need.</div>'
    }

    <div class="grid cols-3">
      ${tile('Agent skills', skills.total ?? 0, 'across 4 packs')}
      ${tile('Recent agent runs', (runs.items ?? []).length, 'all drafts pending review')}
      ${tile(
        'Features ready',
        `${(readiness?.features ?? []).filter((f) => f.ready).length}/${
          (readiness?.features ?? []).length
        }`,
        'credential-dependent',
      )}
    </div>

    <div class="panel">
      <h2 style="margin-top:0">Where to start</h2>
      <ol class="muted" style="margin:0; padding-left:20px; line-height:1.9">
        <li><a href="#/settings">Settings</a> — add the OpenAI key and, if sending outreach, Gmail OAuth.</li>
        <li><a href="#/finance">Finance</a> — import or record monthly figures, then approve them.</li>
        <li><a href="#/fundraising">Fundraising</a> — open a round and build the investor pipeline.</li>
        <li><a href="#/grants">Grants</a> — review discovered funding opportunities by deadline.</li>
      </ol>
    </div>

    <div class="panel">
      <h2 style="margin-top:0">Controls that apply throughout</h2>
      <ul class="muted" style="margin:0; padding-left:20px; line-height:1.9">
        <li>Financial figures are computed by a deterministic engine, never by a language model.</li>
        <li>A figure must be approved before it can appear in anything sent outside the company.</li>
        <li>Outreach approval is bound to exact message text; editing a message revokes it.</li>
        <li>Each recipient can be sent to at most once, enforced by the database.</li>
        <li>Soft circles and signed commitments are reported separately.</li>
      </ul>
    </div>
  `;
}

function tile(label, value, sub) {
  return `
    <div class="metric">
      <div class="label">${escapeHtml(label)}</div>
      <div class="value">${escapeHtml(String(value))}</div>
      <div class="sub">${escapeHtml(sub)}</div>
    </div>`;
}
