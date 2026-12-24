/* Application shell: gate, routing and shared chrome. */

import { api, clearApiKey, setApiKey, setSignedInAs, setToken } from './api.js';
import { ask, html, show } from './ui.js';
import { renderAdmin } from './views/admin.js';
import { renderBanking } from './views/banking.js';
import { renderCampaigns } from './views/campaigns.js';
import { renderCompany } from './views/company.js';
import { renderCompliance } from './views/compliance.js';
import { renderDirectory } from './views/directory.js';
import { renderDocuments } from './views/documents.js';
import { renderErp } from './views/erp.js';
import { renderInbox } from './views/inbox.js';
import { renderSales } from './views/sales.js';
import { renderOverview } from './views/overview.js';
import { renderFinance } from './views/finance.js';
import { renderFundraising } from './views/fundraising.js';
import { renderGrants } from './views/grants.js';
import { renderAgents } from './views/agents.js';
import { renderAutomations } from './views/automations.js';
import { renderMarketing } from './views/marketing.js';
import { renderMeetings } from './views/meetings.js';
import { renderPapers } from './views/papers.js';
import { renderProjects } from './views/projects.js';
import { renderSkills } from './views/skills.js';
import { renderSpending } from './views/spending.js';
import { renderSettings } from './views/settings.js';
import { renderTax } from './views/tax.js';
import { renderWeekly } from './views/weekly.js';

const views = {
  overview: renderOverview,
  inbox: renderInbox,
  weekly: renderWeekly,
  sales: renderSales,
  directory: renderDirectory,
  erp: renderErp,
  company: renderCompany,
  compliance: renderCompliance,
  finance: renderFinance,
  fundraising: renderFundraising,
  campaigns: renderCampaigns,
  grants: renderGrants,
  marketing: renderMarketing,
  papers: renderPapers,
  projects: renderProjects,
  spending: renderSpending,
  banking: renderBanking,
  tax: renderTax,
  documents: renderDocuments,
  meetings: renderMeetings,
  agents: renderAgents,
  automations: renderAutomations,
  skills: renderSkills,
  settings: renderSettings,
  admin: renderAdmin,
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
export const state = { readiness: null, me: null };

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

/** `#/sales/accounts/12` is the view "sales" with the arguments "accounts", "12". */
function currentView() {
  const [name, ...args] = window.location.hash.replace(/^#\//, '').split('/').map(decodeURIComponent);
  return Object.hasOwn(views, name) ? [name, args] : ['overview', []];
}

let shown = 0;

async function route() {
  const [name, args] = currentView();
  // A view still loading when the next is chosen must not overwrite it.
  const turn = ++shown;
  const host = document.createElement('div');

  // The most exact match wins: "sales/leads" has a tab of its own, "sales/orders" has not.
  const here = `#/${[name, ...args].join('/')}/`;
  const tabs = [...document.querySelectorAll('#tabs a')];
  const best = tabs.filter((a) => here.startsWith(`${a.getAttribute('href')}/`))
    .sort((a, b) => b.getAttribute('href').length - a.getAttribute('href').length)[0];
  for (const link of tabs) link.classList.toggle('active', link === best);

  viewHost.innerHTML = '<div class="spinner">Loading…</div>';

  try {
    await views[name](host, args);
  } catch (error) {
    // A failed view must say why rather than leaving a blank panel. 401 is
    // called out separately because it means the key, not the data.
    const isAuth = error?.status === 401;
    host.innerHTML = `
      <div class="banner bad">
        <strong>Could not load this view.</strong>
        <div>${escapeForBanner(error?.message ?? 'Unknown error')}</div>
        ${isAuth ? '<div>Your session has ended. Sign in again.</div>' : ''}
      </div>`;
  }
  if (turn === shown) viewHost.replaceChildren(host);
}

function escapeForBanner(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

/* -- gate ---------------------------------------------------------------- */

/** Who the server says we are. Throws when we are nobody. */
async function identify() {
  state.me = await api.get('/api/auth/me');
  setSignedInAs(state.me.verified ? state.me.name : null);
}

async function enterApp() {
  gate.hidden = true;
  shell.hidden = false;
  document.getElementById('who').textContent = state.me.full_name ?? state.me.name;
  document.getElementById('change-password').hidden = !state.me.verified;
  document.getElementById('sign-out').textContent = state.me.verified ? 'Sign out' : 'Sign in';
  for (const link of document.querySelectorAll('#tabs a[data-needs]')) {
    link.hidden = !link.dataset.needs.split(' ').some((p) => state.me.permissions.includes(p));
  }
  await loadReadiness();
  await route();
  document.getElementById('footer-note').textContent =
    'Figures are computed by the platform. Drafts require review before anything is sent.';
}

function showGate() {
  shell.hidden = true;
  gate.hidden = false;
  document.getElementById('gate-email').focus();
}

document.getElementById('gate-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const error = document.getElementById('gate-error');
  error.hidden = true;
  const value = (id) => document.getElementById(id).value;
  clearApiKey();

  try {
    if (value('gate-email')) {
      const reply = await api.post('/api/auth/login', {
        email: value('gate-email').trim(),
        password: value('gate-password'),
      });
      setToken(reply.token);
    } else {
      setApiKey(value('gate-key').trim());
    }
    await identify();
  } catch (err) {
    clearApiKey();
    error.textContent = err.message;
    error.hidden = false;
    return;
  }
  document.getElementById('gate-password').value = '';
  document.getElementById('gate-key').value = '';
  await enterApp();
});

document.getElementById('sign-out').addEventListener('click', async () => {
  if (state.me?.verified) await api.post('/api/auth/logout').catch(() => null);
  clearApiKey();
  showGate();
});

document.getElementById('change-password').addEventListener('click', () => {
  ask('Change password', [
    { name: 'current', label: 'Current password', type: 'password', required: true },
    { name: 'new', label: 'New password', type: 'password', required: true, hint: 'At least 12 characters. You will be signed out everywhere.' },
  ], async (values) => {
    await api.post('/api/auth/password', values);
    clearApiKey();
    showGate();
  });
});

/* -- search -------------------------------------------------------------- */

const searchBox = document.getElementById('search');
const searchList = document.getElementById('search-results');
let searchTimer;

searchBox.addEventListener('input', () => {
  clearTimeout(searchTimer);
  const q = searchBox.value.trim();
  if (q.length < 2) {
    searchList.hidden = true;
    return;
  }
  searchTimer = setTimeout(async () => {
    try {
      const { items } = await api.get('/api/search', { q });
      if (searchBox.value.trim() !== q) return; // A newer search is on its way.
      show(searchList, items.length
        ? items.map((i) => html`<li><a href="${i.link}">${i.title} <span class="muted">${i.type}</span></a></li>`)
        : html`<li class="muted">Nothing found.</li>`);
      searchList.hidden = false;
    } catch (error) {
      toast(error.message, 'bad');
    }
  }, 250);
});
searchList.addEventListener('click', () => {
  searchList.hidden = true;
  searchBox.value = '';
});
searchBox.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') searchList.hidden = true;
});

window.addEventListener('hashchange', route);

/* -- boot ---------------------------------------------------------------- */

(async function boot() {
  // Also succeeds with nothing stored when the server runs in development
  // without an API_KEY.
  try {
    await identify();
  } catch {
    clearApiKey();
    showGate();
    return;
  }
  await enterApp();
})();
