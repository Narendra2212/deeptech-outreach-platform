/* Fundraising: rounds, pipeline and outreach approval. */

import { api, escapeHtml, money, operator } from '../api.js';
import { featureNote, featureReady, toast } from '../app.js';

const STAGES = [
  'research', 'qualified', 'intro_requested', 'ready_to_contact', 'contacted',
  'meeting', 'diligence', 'partner_meeting', 'term_sheet', 'passed', 'committed',
];

export async function renderFundraising(host) {
  const rounds = await api.get('/api/fundraising/rounds');
  const items = rounds.items ?? [];

  const selectedId =
    sessionStorage.getItem('aerora.roundId') ??
    (items.length ? String(items[0].id) : '');

  let progress = null;
  let targets = { items: [] };
  if (selectedId) {
    [progress, targets] = await Promise.all([
      api.get(`/api/fundraising/rounds/${selectedId}/progress`).catch(() => null),
      api.get(`/api/fundraising/rounds/${selectedId}/targets`).catch(() => ({ items: [] })),
    ]);
  }

  host.innerHTML = `
    <h1>Fundraising</h1>
    <p class="muted">
      Pipeline, round progress and outreach. Soft circles and signed
      commitments are reported separately.
    </p>

    ${roundSelector(items, selectedId)}
    ${items.length ? '' : newRoundPanel()}
    ${progress ? progressPanel(progress) : ''}
    ${selectedId ? pipelinePanel(targets) : ''}
    ${selectedId ? messagesPanel() : ''}
  `;

  wire(host, selectedId);
}

function roundSelector(items, selectedId) {
  if (!items.length) return '';
  return `
    <div class="panel">
      <div class="row">
        <div class="field" style="margin:0; flex:1 1 280px">
          <label for="round">Round</label>
          <select id="round">
            ${items
              .map(
                (r) =>
                  `<option value="${r.id}" ${
                    String(r.id) === selectedId ? 'selected' : ''
                  }>${escapeHtml(r.name)} — ${escapeHtml(r.stage)} (${escapeHtml(
                    r.status,
                  )})</option>`,
              )
              .join('')}
          </select>
        </div>
      </div>
    </div>`;
}

function newRoundPanel() {
  return `
    <div class="panel">
      <h2 style="margin-top:0">No rounds yet</h2>
      <p class="muted">Create one to start building a pipeline.</p>
      <form id="new-round">
        <div class="row">
          <div class="field" style="flex:1 1 220px">
            <label for="nr-name">Name</label>
            <input id="nr-name" placeholder="Seed 2027" required />
          </div>
          <div class="field">
            <label for="nr-stage">Stage</label>
            <select id="nr-stage">
              <option value="pre_seed">pre-seed</option>
              <option value="seed" selected>seed</option>
              <option value="series_a">series A</option>
            </select>
          </div>
          <div class="field" style="flex:1 1 160px">
            <label for="nr-target">Target amount</label>
            <input id="nr-target" placeholder="50000000" inputmode="decimal" />
          </div>
          <div class="field" style="flex:1 1 140px">
            <label for="nr-min">Min cheque</label>
            <input id="nr-min" placeholder="2000000" inputmode="decimal" />
          </div>
          <div class="field" style="flex:1 1 140px">
            <label for="nr-max">Max cheque</label>
            <input id="nr-max" placeholder="15000000" inputmode="decimal" />
          </div>
          <button type="submit" class="primary">Create round</button>
        </div>
      </form>
    </div>`;
}

function progressPanel(p) {
  return `
    <div class="panel">
      <div class="panel-head"><h2 style="margin:0">Round progress</h2></div>
      <div class="grid cols-3">
        <div class="metric">
          <div class="label">Signed / wired</div>
          <div class="value">${money(p.hard_committed)}</div>
          <div class="sub">of ${money(p.target_amount)} target</div>
        </div>
        <div class="metric">
          <div class="label">Soft circled</div>
          <div class="value">${money(p.soft_committed)}</div>
          <div class="sub">indicated, not closed</div>
        </div>
        <div class="metric">
          <div class="label">Remaining</div>
          <div class="value">${money(p.remaining_against_hard)}</div>
          <div class="sub">against signed only</div>
        </div>
        <div class="metric">
          <div class="label">Active targets</div>
          <div class="value">${escapeHtml(String(p.active_targets ?? 0))}</div>
          <div class="sub">${escapeHtml(String(p.passed ?? 0))} passed, ${escapeHtml(
            String(p.committed ?? 0),
          )} committed</div>
        </div>
      </div>
      <p class="hint">
        Remaining counts signed and wired commitments only. A soft circle is an
        indication, and reporting the two together overstates a round.
      </p>
    </div>`;
}

function pipelinePanel(targets) {
  const items = targets.items ?? [];
  if (!items.length) {
    return `<div class="panel"><h2 style="margin-top:0">Pipeline</h2>
      <p class="empty">No targets in this round yet.</p></div>`;
  }

  const rows = items
    .map(
      (t) => `
      <tr>
        <td class="num">${escapeHtml(String(t.priority))}</td>
        <td><span class="pill ${t.is_terminal ? 'neutral' : 'ok'}">${escapeHtml(
          t.stage,
        )}</span></td>
        <td class="num">${t.fit_score ? escapeHtml(t.fit_score) : '—'}</td>
        <td>${
          t.fit_rationale
            ? `<button class="link small show-rationale" data-id="${t.id}">Why?</button>`
            : '<span class="muted">not scored</span>'
        }</td>
        <td>
          <select class="advance-stage small" data-id="${t.id}">
            <option value="">Move to…</option>
            ${STAGES.filter((s) => s !== t.stage)
              .map((s) => `<option value="${s}">${s}</option>`)
              .join('')}
          </select>
        </td>
      </tr>
      <tr class="rationale-row" id="rationale-${t.id}" hidden>
        <td colspan="5"><pre class="output">${escapeHtml(
          t.fit_rationale ?? '',
        )}</pre></td>
      </tr>`,
    )
    .join('');

  return `
    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">Pipeline</h2>
        <span class="muted">${items.length} targets</span>
      </div>
      <table>
        <thead>
          <tr><th class="num">Priority</th><th>Stage</th><th class="num">Fit</th>
              <th>Rationale</th><th>Advance</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="hint">
        Every stage change is journalled. Moving to "passed" or "committed"
        requires a reason, and moving backwards must be confirmed.
      </p>
    </div>`;
}

function messagesPanel() {
  const canSend = featureReady('outreach_send');
  return `
    <div class="panel">
      <div class="panel-head"><h2 style="margin:0">Outreach</h2></div>
      ${
        canSend
          ? ''
          : `<div class="banner warn">
               <strong>Sending is not configured.</strong>
               <div>${escapeHtml(featureNote('outreach_send'))}</div>
               <div>Messages can still be drafted and approved.</div>
             </div>`
      }
      <form id="new-message">
        <div class="field">
          <label for="msg-to">Recipient</label>
          <input id="msg-to" type="email" placeholder="partner@fund.example" required />
        </div>
        <div class="field">
          <label for="msg-subject">Subject</label>
          <input id="msg-subject" required
                 placeholder="Aerora Dynamics — seed round" />
        </div>
        <div class="field">
          <label for="msg-body">Message</label>
          <textarea id="msg-body" required
                    placeholder="Written by you. Nothing is generated or sent without approval."></textarea>
        </div>
        <button type="submit" class="primary">Save draft</button>
      </form>
      <p class="hint">
        Drafts are created unapproved. Approval binds to the exact text: editing
        a message afterwards revokes it and it must be reviewed again.
      </p>
    </div>`;
}

function wire(host, roundId) {
  const select = host.querySelector('#round');
  if (select) {
    select.addEventListener('change', () => {
      sessionStorage.setItem('aerora.roundId', select.value);
      renderFundraising(host);
    });
  }

  const newRound = host.querySelector('#new-round');
  if (newRound) {
    newRound.addEventListener('submit', async (event) => {
      event.preventDefault();
      const body = {
        name: host.querySelector('#nr-name').value.trim(),
        stage: host.querySelector('#nr-stage').value,
      };
      for (const [field, id] of [
        ['target_amount', '#nr-target'],
        ['minimum_check', '#nr-min'],
        ['maximum_check', '#nr-max'],
      ]) {
        const value = host.querySelector(id).value.trim();
        if (value) body[field] = value;
      }
      try {
        const created = await api.post('/api/fundraising/rounds', body);
        sessionStorage.setItem('aerora.roundId', String(created.id));
        toast('Round created.');
        renderFundraising(host);
      } catch (error) {
        toast(`Could not create round: ${error.message}`, 'bad');
      }
    });
  }

  for (const button of host.querySelectorAll('.show-rationale')) {
    button.addEventListener('click', () => {
      const row = host.querySelector(`#rationale-${button.dataset.id}`);
      if (row) row.hidden = !row.hidden;
    });
  }

  for (const dropdown of host.querySelectorAll('.advance-stage')) {
    dropdown.addEventListener('change', async () => {
      const stage = dropdown.value;
      if (!stage) return;

      const terminal = stage === 'passed' || stage === 'committed';
      let reason = null;
      if (terminal) {
        reason = window.prompt(`Why is this target moving to "${stage}"?`);
        if (!reason || !reason.trim()) {
          toast(`A reason is required to move a target to ${stage}.`, 'bad');
          dropdown.value = '';
          return;
        }
      }

      try {
        await api.post(`/api/fundraising/targets/${dropdown.dataset.id}/transition`, {
          to_stage: stage,
          actor: operator(),
          reason,
        });
        toast(`Moved to ${stage}.`);
        renderFundraising(host);
      } catch (error) {
        // A backwards move is refused unless explicitly allowed; offer that
        // rather than leaving the operator stuck.
        if (error.status === 409 && /behind|terminal/.test(error.message)) {
          if (window.confirm(`${error.message}\n\nMove it back anyway?`)) {
            try {
              await api.post(
                `/api/fundraising/targets/${dropdown.dataset.id}/transition`,
                { to_stage: stage, actor: operator(), reason, allow_regression: true },
              );
              toast(`Moved back to ${stage}.`);
              renderFundraising(host);
              return;
            } catch (retry) {
              toast(retry.message, 'bad');
            }
          }
        } else {
          toast(error.message, 'bad');
        }
        dropdown.value = '';
      }
    });
  }

  const newMessage = host.querySelector('#new-message');
  if (newMessage) {
    newMessage.addEventListener('submit', async (event) => {
      event.preventDefault();
      try {
        const created = await api.post('/api/fundraising/messages', {
          recipient_address: host.querySelector('#msg-to').value.trim(),
          subject: host.querySelector('#msg-subject').value.trim(),
          body_text: host.querySelector('#msg-body').value,
          round_id: roundId ? Number(roundId) : null,
        });
        toast(`Draft saved (message ${created.id}). Approve it before sending.`);
        newMessage.reset();
      } catch (error) {
        toast(`Could not save draft: ${error.message}`, 'bad');
      }
    });
  }
}
