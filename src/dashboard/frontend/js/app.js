/* Application shell: gate, routing and shared chrome. */

import { api, clearApiKey, setApiKey } from './api.js';
import { renderOverview } from './views/overview.js';
import { renderFinance } from './views/finance.js';
import { renderFundraising } from './views/fundraising.js';
import { renderGrants } from './views/grants.js';
import { renderAgents } from './views/agents.js';
import { renderSkills } from './views/skills.js';
import { renderSettings } from './views/settings.js';

const views = {
  overview: renderOverview,
  finance: renderFinance,
  fundraising: renderFundraising,
  grants: renderGrants,
  agents: renderAgents,
  skills: renderSkills,
  settings: renderSettings,
};

const gate = document.getElementById('gate');
const shell = document.getElementById('shell');
const viewHost = document.getElementById('view');

/** Transient status message. Errors stay visible longer than confirmations. */
export function toast(message, tone = 'ok') {
  const node = document.getElementById('toast');
  node.textContent = message;
  node.className = `toast${tone === 'bad' ? ' bad' : ''}`;
  node.hidden = false;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => {
    node.hidden = true;
  }, tone === 'bad' ? 7000 : 3200);
}

/** Readiness is cached per load so every view can check it cheaply. */
export const state = { readiness: null };

async function loadReadiness() {
  try {
    state.readiness = await api.get('/api/settings/readiness');
  } catch {
    state.readiness = null;
  }

  const pill = document.getElementById('readiness-pill');
  if (!state.readiness) {
    pill.textContent = 'status unknown';
    pill.className = 'pill neutral';
    return;
  }

  const features = state.readiness.features ?? [];
  const ready = features.filter((f) => f.ready).length;
  pill.textContent = `${ready}/${features.length} features configured`;
  pill.className = `pill ${ready === features.length ? 'ok' : 'warn'}`;
}

/** Whether a named feature has the credentials it needs. */
export function featureReady(key) {
  const feature = (state.readiness?.features ?? []).find((f) => f.key === key);
  return feature ? feature.ready : false;
}

export function featureNote(key) {
  const feature = (state.readiness?.features ?? []).find((f) => f.key === key);
  if (!feature || feature.ready) return '';
  const missing = (feature.missing ?? []).join(', ');
  return missing
    ? `${feature.note} Missing: ${missing}.`
    : feature.note ?? '';
}

function currentView() {
  const hash = window.location.hash.replace(/^#\//, '');
  return views[hash] ? hash : 'overview';
}

async function route() {
  const name = currentView();

  for (const link of document.querySelectorAll('#tabs a')) {
    link.classList.toggle('active', link.dataset.view === name);
  }

  viewHost.innerHTML = '<div class="spinner">Loading…</div>';

  try {
    await views[name](viewHost);
  } catch (error) {
    // A failed view must say why rather than leaving a blank panel. 401 is
    // called out separately because it means the key, not the data.
    const isAuth = error?.status === 401;
    viewHost.innerHTML = `
      <div class="banner bad">
        <strong>Could not load this view.</strong>
        <div>${escapeForBanner(error?.message ?? 'Unknown error')}</div>
        ${isAuth ? '<div>The API key was rejected. Sign out and re-enter it.</div>' : ''}
      </div>`;
  }
}

function escapeForBanner(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

/* -- gate ---------------------------------------------------------------- */

async function verifyKey() {
  // /health is unauthenticated, so a successful call proves the server is up
  // but not that the key is right. An authenticated endpoint is used instead.
  await api.get('/api/skills', { pack: 'cfo' });
}

async function enterApp() {
  gate.hidden = true;
  shell.hidden = false;
  await loadReadiness();
  await route();
  document.getElementById('footer-note').textContent =
    'Figures are computed by the platform. Drafts require review before anything is sent.';
}

document.getElementById('gate-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const error = document.getElementById('gate-error');
  error.hidden = true;

  setApiKey(document.getElementById('gate-key').value.trim());

  try {
    await verifyKey();
  } catch (err) {
    clearApiKey();
    error.textContent =
      err?.status === 401
        ? 'That key was rejected by the server.'
        : `Could not reach the API: ${err.message}`;
    error.hidden = false;
    return;
  }

  await enterApp();
});

document.getElementById('sign-out').addEventListener('click', () => {
  clearApiKey();
  window.location.reload();
});

window.addEventListener('hashchange', route);

/* -- boot ---------------------------------------------------------------- */

(async function boot() {
  // Try the stored key first, including the empty-key case, which is valid
  // when the server has no API_KEY configured.
  try {
    await verifyKey();
    await enterApp();
  } catch {
    gate.hidden = false;
    document.getElementById('gate-key').focus();
  }
})();
