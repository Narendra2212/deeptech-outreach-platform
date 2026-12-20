/* Agents: run CFO skills and review what they produced. */

import { api, dateTime, escapeHtml, operator, statusPill } from '../api.js';
import { featureNote, featureReady, toast } from '../app.js';

export async function renderAgents(host) {
  const [runs, skills] = await Promise.all([
    api.get('/api/agents/runs', { limit: 30 }),
    api.get('/api/agents/cfo/skills').catch(() => ({ items: [] })),
  ]);

  const ready = featureReady('agents');

  host.innerHTML = `
    <h1>Agents</h1>
    <p class="muted">
      Agents draft prose from figures the platform computed. They never
      calculate a financial value themselves.
    </p>

    ${
      ready
        ? ''
        : `<div class="banner warn">
             <strong>No language model configured.</strong>
             <div>${escapeHtml(featureNote('agents'))}</div>
             <div>Add the key in <a href="#/settings">Settings</a>.</div>
           </div>`
    }

    <div class="panel">
      <div class="panel-head"><h2 style="margin:0">Run a CFO skill</h2></div>
      <form id="run-form">
        <div class="field">
          <label for="run-request">Request</label>
          <input id="run-request" ${ready ? '' : 'disabled'}
                 placeholder="What is our cash position?" required />
        </div>
        <div class="row">
          <div class="field" style="flex:1 1 240px">
            <label for="run-skill">Skill (optional)</label>
            <select id="run-skill" ${ready ? '' : 'disabled'}>
              <option value="">Select automatically from the request</option>
              ${(skills.items ?? [])
                .map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`)
                .join('')}
            </select>
          </div>
          <div class="field" style="flex:1 1 180px">
            <label for="run-cash">Opening cash</label>
            <input id="run-cash" ${ready ? '' : 'disabled'} inputmode="decimal"
                   value="${escapeHtml(sessionStorage.getItem('aerora.openingCash') ?? '')}"
                   placeholder="20000000" required />
          </div>
          <div class="field" style="flex:0 0 auto">
            <label for="run-external">
              <input type="checkbox" id="run-external" style="width:auto"
                     ${ready ? '' : 'disabled'} />
              Approved actuals only
            </label>
          </div>
          <button type="submit" class="primary" ${ready ? '' : 'disabled'}>Run</button>
        </div>
      </form>
      <p class="hint">
        "Approved actuals only" is required for anything going to an investor
        or the board. Without it the run may quote provisional figures and the
        output is marked unpublishable.
      </p>
    </div>

    ${runsPanel(runs)}
  `;

  wire(host);
}

function runsPanel(runs) {
  const items = runs.items ?? [];
  if (!items.length) {
    return `<div class="panel"><h2 style="margin-top:0">Runs</h2>
      <p class="empty">No agent runs recorded yet.</p></div>`;
  }

  const rows = items
    .map(
      (run) => `
      <tr>
        <td class="mono">${escapeHtml(dateTime(run.created_at))}</td>
        <td>${escapeHtml(run.skill_name)}</td>
        <td>${statusPill(run.review_status)}</td>
        <td>${
          run.is_publishable
            ? '<span class="pill ok">publishable</span>'
            : '<span class="pill neutral">not publishable</span>'
        }</td>
        <td>
          <div class="inline-actions">
            <button class="link small view-run" data-id="${run.id}">View</button>
            ${
              run.review_status === 'draft'
                ? `<button class="small primary approve-run" data-id="${run.id}">Approve</button>
                   <button class="small reject-run" data-id="${run.id}">Reject</button>`
                : ''
            }
          </div>
        </td>
      </tr>
      <tr id="run-detail-${run.id}" hidden>
        <td colspan="5">
          ${
            (run.warnings ?? []).length
              ? `<div class="banner warn">${(run.warnings ?? [])
                  .map((w) => escapeHtml(w))
                  .join('<br />')}</div>`
              : ''
          }
          <p class="muted" style="font-size:13px">
            Figures as of ${escapeHtml(run.figures_month ?? '—')}
            (${escapeHtml(run.figures_basis ?? '—')},
            ${run.figures_approved ? 'approved' : 'unapproved'}):
            <span class="mono">${escapeHtml(
              JSON.stringify(run.figures_used ?? {}),
            )}</span>
          </p>
          <pre class="output">${escapeHtml(run.output ?? '')}</pre>
        </td>
      </tr>`,
    )
    .join('');

  return `
    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">Runs</h2>
        <span class="muted">${items.length} most recent</span>
      </div>
      <table>
        <thead><tr><th>When</th><th>Skill</th><th>Review</th>
                   <th>External use</th><th>Action</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="hint">
        Approving a run reviews the write-up, not the figures it quoted. A run
        citing provisional numbers stays unpublishable however often it is
        approved.
      </p>
    </div>`;
}

function wire(host) {
  const form = host.querySelector('#run-form');
  form?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const cash = host.querySelector('#run-cash').value.trim();
    sessionStorage.setItem('aerora.openingCash', cash);

    const button = form.querySelector('button[type=submit]');
    button.disabled = true;
    button.textContent = 'Running…';

    try {
      const run = await api.post('/api/agents/cfo/run', {
        request: host.querySelector('#run-request').value.trim(),
        actor: operator(),
        opening_cash: cash,
        skill: host.querySelector('#run-skill').value || null,
        for_external_use: host.querySelector('#run-external').checked,
      });
      toast(`Ran ${run.skill_name}. Saved as a draft pending review.`);
      renderAgents(host);
    } catch (error) {
      toast(error.message, 'bad');
      button.disabled = false;
      button.textContent = 'Run';
    }
  });

  for (const button of host.querySelectorAll('.view-run')) {
    button.addEventListener('click', () => {
      const row = host.querySelector(`#run-detail-${button.dataset.id}`);
      if (row) row.hidden = !row.hidden;
    });
  }

  for (const button of host.querySelectorAll('.approve-run')) {
    button.addEventListener('click', async () => {
      try {
        await api.post(`/api/agents/runs/${button.dataset.id}/approve`, {
          actor: operator(),
        });
        toast('Run approved.');
        renderAgents(host);
      } catch (error) {
        toast(error.message, 'bad');
      }
    });
  }

  for (const button of host.querySelectorAll('.reject-run')) {
    button.addEventListener('click', async () => {
      const reason = window.prompt('Why is this run being rejected?');
      if (!reason || !reason.trim()) {
        toast('A reason is required to reject a run.', 'bad');
        return;
      }
      try {
        await api.post(`/api/agents/runs/${button.dataset.id}/reject`, {
          actor: operator(),
          reason,
        });
        toast('Run rejected.');
        renderAgents(host);
      } catch (error) {
        toast(error.message, 'bad');
      }
    });
  }
}
