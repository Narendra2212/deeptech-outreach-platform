/* Settings: configure credentials from the interface.
 *
 * Nothing here ever displays a stored secret. The API returns a masked hint
 * only, inputs start empty, and a saved value is cleared from the field
 * immediately so it does not sit in the DOM.
 */

import { api, dateTime, escapeHtml, operator } from '../api.js';
import { toast } from '../app.js';

export async function renderSettings(host) {
  const [credentials, readiness] = await Promise.all([
    api.get('/api/settings/credentials'),
    api.get('/api/settings/readiness'),
  ]);

  host.innerHTML = `
    <h1>Settings</h1>
    <p class="muted">
      Credentials are encrypted before storage and never returned by the API.
      Only the last four characters are shown, so you can confirm which key is
      configured without disclosing it.
    </p>

    ${encryptionBanner(credentials)}
    ${readinessPanel(readiness)}
    ${groupsMarkup(credentials)}

    <div class="panel">
      <h2>What is not covered here</h2>
      <p class="muted">
        The master key <code>SECRET_ENCRYPTION_KEY</code> stays in the server
        environment: it is the one value that cannot be set from this page,
        because it is what protects everything on it. Anyone holding both the
        database and that key holds every credential. A managed secrets service
        with rotation remains a production requirement — see
        <code>docs/DEPLOYMENT_READINESS.md</code>.
      </p>
    </div>
  `;

  wireForms(host);
}

function encryptionBanner(credentials) {
  if (credentials.encryption_configured) return '';
  return `
    <div class="banner bad">
      <strong>Credential storage is unavailable.</strong>
      <div>${escapeHtml(credentials.message ?? '')}</div>
      <div style="margin-top:8px">
        Generate a key with:
        <code>python -c "from src.config.secrets import generate_master_key; print(generate_master_key())"</code>
        then set <code>SECRET_ENCRYPTION_KEY</code> and restart.
      </div>
    </div>`;
}

function readinessPanel(readiness) {
  const rows = (readiness.features ?? [])
    .map((feature) => {
      const tone = feature.ready ? 'ok' : 'warn';
      const label = feature.ready ? 'ready' : 'not configured';
      const missing = (feature.missing ?? []).length
        ? `<div class="muted" style="font-size:13px">Missing: ${escapeHtml(
            feature.missing.join(', '),
          )}</div>`
        : '';
      return `
        <tr>
          <td><strong>${escapeHtml(feature.label)}</strong>${missing}</td>
          <td><span class="pill ${tone}">${label}</span></td>
          <td class="muted">${escapeHtml(feature.note ?? '')}</td>
        </tr>`;
    })
    .join('');

  return `
    <div class="panel">
      <div class="panel-head"><h2 style="margin:0">Feature readiness</h2></div>
      <table>
        <thead><tr><th>Feature</th><th>Status</th><th>Note</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>`;
}

function groupsMarkup(credentials) {
  const groups = credentials.groups ?? [
    { name: 'Credentials', items: credentials.items ?? [] },
  ];
  const disabled = credentials.encryption_configured ? '' : 'disabled';

  return groups
    .map(
      (group) => `
      <div class="panel">
        <div class="panel-head">
          <h2 style="margin:0">${escapeHtml(group.name)}</h2>
        </div>
        ${group.items.map((item) => fieldMarkup(item, disabled)).join('')}
      </div>`,
    )
    .join('');
}

function fieldMarkup(item, disabled) {
  const status = item.is_set
    ? `<span class="pill ok">set</span> <span class="mono muted">${escapeHtml(
        item.hint ?? '',
      )}</span>`
    : '<span class="pill neutral">not set</span>';

  const updated = item.updated_at
    ? `<div class="muted" style="font-size:12px">Last changed ${escapeHtml(
        dateTime(item.updated_at),
      )} by ${escapeHtml(item.updated_by ?? 'unknown')}</div>`
    : '';

  return `
    <form class="field credential-form" data-name="${escapeHtml(item.name)}"
          style="border-top:1px solid var(--line); padding-top:14px; margin-top:14px">
      <label for="cred-${escapeHtml(item.name)}">
        ${escapeHtml(item.label)} ${status}
      </label>
      <p class="hint">${escapeHtml(item.help_text ?? '')}</p>
      <div class="row">
        <div style="flex:1 1 320px">
          <input id="cred-${escapeHtml(item.name)}" type="password"
                 autocomplete="new-password" ${disabled}
                 placeholder="${escapeHtml(
                   item.is_set ? 'Enter a new value to replace' : item.placeholder ?? '',
                 )}" />
        </div>
        <button type="submit" class="primary" ${disabled}>Save</button>
        ${
          item.is_set
            ? `<button type="button" class="danger clear-credential" ${disabled}>Clear</button>`
            : ''
        }
      </div>
      ${updated}
    </form>`;
}

function wireForms(host) {
  for (const form of host.querySelectorAll('.credential-form')) {
    const name = form.dataset.name;
    const input = form.querySelector('input');

    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const value = input.value;

      if (!value.trim()) {
        toast('Enter a value before saving.', 'bad');
        return;
      }

      try {
        await api.put(`/api/settings/credentials/${encodeURIComponent(name)}`, {
          value,
          actor: operator(),
        });
        // Clear immediately: a saved secret should not linger in the DOM.
        input.value = '';
        toast(`${name} saved.`);
        await renderSettings(host);
      } catch (error) {
        toast(`Could not save ${name}: ${error.message}`, 'bad');
      }
    });

    const clear = form.querySelector('.clear-credential');
    if (clear) {
      clear.addEventListener('click', async () => {
        if (
          !window.confirm(
            `Clear ${name}? Features depending on it will stop working until it is set again.`,
          )
        ) {
          return;
        }
        try {
          await api.del(`/api/settings/credentials/${encodeURIComponent(name)}`, {
            actor: operator(),
          });
          toast(`${name} cleared.`);
          await renderSettings(host);
        } catch (error) {
          toast(`Could not clear ${name}: ${error.message}`, 'bad');
        }
      });
    }
  }
}
