/* Finance: periods, approval and derived metrics. */

import { api, escapeHtml, money, operator, percent, statusPill } from '../api.js';
import { toast } from '../app.js';

/** Opening cash is required by the API and never inferred, so it is asked for
 *  once and remembered for the session rather than defaulted to zero. */
function openingCash() {
  return sessionStorage.getItem('aerora.openingCash') ?? '';
}

export async function renderFinance(host) {
  const basis = sessionStorage.getItem('aerora.basis') ?? 'actual';
  const cash = openingCash();

  const periods = await api.get('/api/finance/periods', { basis });

  let metrics = null;
  let metricsError = null;
  if (cash) {
    try {
      metrics = await api.get('/api/finance/metrics', {
        opening_cash: cash,
        basis,
      });
    } catch (error) {
      metricsError = error.message;
    }
  }

  host.innerHTML = `
    <h1>Finance</h1>
    <p class="muted">
      Figures are computed by the platform's deterministic engine. Actuals and
      forecasts are never combined.
    </p>

    <div class="panel">
      <div class="row">
        <div class="field" style="margin:0">
          <label for="basis">Basis</label>
          <select id="basis">
            ${['actual', 'forecast', 'assumption']
              .map(
                (b) =>
                  `<option value="${b}" ${b === basis ? 'selected' : ''}>${b}</option>`,
              )
              .join('')}
          </select>
        </div>
        <div class="field" style="margin:0; flex:1 1 220px">
          <label for="opening-cash">Opening cash</label>
          <input id="opening-cash" value="${escapeHtml(cash)}"
                 placeholder="e.g. 20000000" inputmode="decimal" />
        </div>
        <button id="apply-basis" class="primary">Apply</button>
      </div>
      <p class="hint">
        Opening cash is the balance before the first recorded month. It is
        required rather than assumed: every later cash figure and the runway
        depend on it.
      </p>
    </div>

    ${metricsMarkup(metrics, metricsError, cash, basis)}
    ${periodsMarkup(periods, basis)}
  `;

  host.querySelector('#apply-basis').addEventListener('click', () => {
    sessionStorage.setItem('aerora.basis', host.querySelector('#basis').value);
    sessionStorage.setItem(
      'aerora.openingCash',
      host.querySelector('#opening-cash').value.trim(),
    );
    renderFinance(host);
  });

  wireApprovals(host);
}

function metricsMarkup(metrics, error, cash, basis) {
  if (!cash) {
    return `<div class="banner info">
      Enter opening cash above to compute burn, runway and growth.
    </div>`;
  }
  if (error) {
    return `<div class="banner warn"><strong>No metrics.</strong> ${escapeHtml(
      error,
    )}</div>`;
  }
  if (!metrics) return '';

  const runway = metrics.cash_flow_positive
    ? 'cash-flow positive'
    : `${escapeHtml(metrics.runway_months ?? '—')} months`;

  return `
    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">Headline — ${escapeHtml(metrics.month)}</h2>
        <span class="muted">${escapeHtml(basis)}${
          metrics.approved_only ? ', approved only' : ', includes unapproved'
        }</span>
      </div>
      <div class="grid cols-3">
        ${metric('Revenue', money(metrics.revenue), `MoM ${percent(metrics.mom_revenue_growth)}`)}
        ${metric('Run-rate (12x)', money(metrics.arr_run_rate), 'annualised from the month')}
        ${metric('Net burn (3-mo avg)', money(metrics.monthly_burn), 'signed mean P&L')}
        ${metric('Cash', money(metrics.cash), 'closing balance')}
        ${metric('Runway', runway, metrics.zero_cash_month ? `zero cash ${escapeHtml(metrics.zero_cash_month)}` : '')}
        ${metric('Months of data', metrics.months_of_data ?? '—', 'periods with figures')}
      </div>
    </div>`;
}

function metric(label, value, sub) {
  return `
    <div class="metric">
      <div class="label">${escapeHtml(label)}</div>
      <div class="value">${value}</div>
      <div class="sub">${sub ?? ''}</div>
    </div>`;
}

function periodsMarkup(periods, basis) {
  const items = periods.items ?? [];
  if (!items.length) {
    return `
      <div class="panel">
        <h2 style="margin-top:0">Periods</h2>
        <p class="empty">
          No ${escapeHtml(basis)} periods recorded. Import them with
          <code>deeptech import-financials</code> or POST /api/finance/periods.
        </p>
      </div>`;
  }

  const rows = items
    .map(
      (p) => `
      <tr>
        <td class="mono">${escapeHtml(p.month)}</td>
        <td>${statusPill(p.review_status)}</td>
        <td class="num">${money(p.saas)}</td>
        <td class="num">${money(p.payroll)}</td>
        <td class="num">${money(p.inflow)}</td>
        <td class="num">${escapeHtml(String(p.headcount ?? '—'))}</td>
        <td>
          <div class="inline-actions">
            ${
              p.is_approved
                ? `<button class="small reject-period" data-id="${p.id}">Reject</button>`
                : `<button class="small primary approve-period" data-id="${p.id}">Approve</button>`
            }
          </div>
        </td>
      </tr>`,
    )
    .join('');

  return `
    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">Periods</h2>
        <span class="muted">${items.length} recorded</span>
      </div>
      <table>
        <thead>
          <tr>
            <th>Month</th><th>Review</th>
            <th class="num">SaaS</th><th class="num">Payroll</th>
            <th class="num">Inflow</th><th class="num">Headcount</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="hint">
        Only approved actuals may be used in an investor update or board report.
      </p>
    </div>`;
}

function wireApprovals(host) {
  for (const button of host.querySelectorAll('.approve-period')) {
    button.addEventListener('click', async () => {
      const id = button.dataset.id;
      if (!window.confirm('Approve this period for external use?')) return;
      try {
        await api.post(`/api/finance/periods/${id}/approve`, {
          actor: operator(),
          reason: 'Approved from the dashboard',
        });
        toast('Period approved.');
        renderFinance(host);
      } catch (error) {
        toast(`Could not approve: ${error.message}`, 'bad');
      }
    });
  }

  for (const button of host.querySelectorAll('.reject-period')) {
    button.addEventListener('click', async () => {
      const id = button.dataset.id;
      // A reason is mandatory server-side; asking here avoids a 422.
      const reason = window.prompt('Why is this period being rejected?');
      if (!reason || !reason.trim()) {
        toast('A reason is required to reject a period.', 'bad');
        return;
      }
      try {
        await api.post(`/api/finance/periods/${id}/reject`, {
          actor: operator(),
          reason,
        });
        toast('Period rejected.');
        renderFinance(host);
      } catch (error) {
        toast(`Could not reject: ${error.message}`, 'bad');
      }
    });
  }
}
