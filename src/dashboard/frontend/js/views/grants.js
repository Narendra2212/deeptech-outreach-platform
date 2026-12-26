/* Grants: programmes found, and applications from checklist to money spent. */

import {
  aiMissing, aiUse, autopilot, checklist, followWork, progress, searchFields, sectionActions, sections, siteFields, sitesOf, stepBar, stopWork,
} from '../ai.js';
import { api, money } from '../api.js';
import { toast } from '../app.js';
import { clearable } from '../outreach.js';
import { ask, button, can, download, facts, html, panel, people, pill, raw, reload, show, sourceLink, subtabs, table, words } from '../ui.js';

const G = '/api/grants';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);

export async function renderGrants(host, [tab = 'found', id] = []) {
  const nav = html`<h1>Grants</h1>${subtabs('grants', ['found', 'applications', 'sources'], tab)}`;
  if (tab === 'applications' && id) await renderApplication(host, nav, id);
  else if (tab === 'applications') await renderApplications(host, nav);
  else if (tab === 'sources') await renderSources(host, nav);
  else if (id && /^\d+$/.test(id)) await renderProgramme(host, nav, id);
  else await renderFound(host, nav, id);
}

const range = (g) => {
  if (!g.funding_max && !g.funding_min) return '';
  const top = money(g.funding_max ?? g.funding_min, g.currency ?? '');
  return g.funding_min && g.funding_max && g.funding_min !== g.funding_max ? `${money(g.funding_min, g.currency ?? '')} to ${top}` : top;
};
const closes = (g) => html`${g.is_rolling ? 'rolling' : g.deadline ?? 'not found'} ${pill(g.assessment.urgency)}`;
const ORDERS = { relevance: 'Most relevant', closing: 'Closing soonest', newest: 'Newest' };

async function start(id) {
  const made = await api.post(`${G}/applications`, { opportunity_id: id });
  window.location.hash = `#/grants/applications/${made.id}`;
}

const pdf = () => ask('Read PDF guidelines', [
  { name: 'name', label: 'Programme', required: true },
  { name: 'source_url', label: 'Where the PDF is published', type: 'url', required: true },
  { name: 'country', label: 'Funder\'s country', value: 'India' },
  { name: 'file', label: 'The PDF', type: 'file', required: true },
], async ({ file, ...v }) => {
  const made = await api.upload(`${G}/found/pdf`, file, v);
  window.location.hash = `#/grants/found/${made.id}`;
}, 'Read');

/* -- AI: searching and weighing ------------------------------------------------------ */

const prepareField = (brief) => ({
  name: 'prepare', label: 'Also start applications for the two best and write their first text', type: 'checkbox', value: brief ? Boolean(brief.prepare) : false,
  hint: 'Drafts only. You answer the open questions, approve, and submit on the funder\'s portal yourself.',
});
const grantBrief = (v) => ({
  who: v.who, places: v.places, how_many: v.how_many, websites: sitesOf(v.websites), search: v.search ?? true, prepare: Boolean(v.prepare),
});

const today30 = () => new Date(Date.now() + 30 * 86_400_000).toISOString().slice(0, 10);
const fitOf = (g) => g.detail?.fit?.percent ?? null;
const mayApply = (g) => ['eligible', 'potentially_eligible'].includes(g.eligibility.outcome);
const FILTERS = [
  ['all', 'All', () => true], ['may', 'We may apply', mayApply], ['fits', 'Suits us', (g) => fitOf(g) >= 60],
  ['soon', 'Closes within 30 days', (g) => g.deadline && g.deadline >= today() && g.deadline <= today30()],
  ['check', 'To check', (g) => g.eligibility.outcome === 'requires_manual_verification' || g.eligibility.outcome === 'insufficient_information'],
  ['unread', 'Not read by AI', (g) => !g.detail?.fit],
];
const view = { filter: 'all', text: '' };

const meter = (fit) => (fit?.percent === null || fit?.percent === undefined ? html`<p class="muted">Suits us: not known yet</p>`
  : html`<div class="meter"><span>Suits us</span><progress max="100" value="${String(fit.percent)}" aria-label="Suits us"></progress><b>${String(fit.percent)}%</b></div>
    ${fit.is_solid ? '' : html`<p class="hint">Only ${String(fit.judged)} of ${String(fit.criteria.length)} questions could be judged.</p>`}`);

const weighed = (fit) => html`${fit.criteria.map((c) => html`<h4>${c.label} ${pill(c.verdict ?? 'unknown')}</h4>
    ${c.note ? html`<p>${c.note}</p>` : ''}${c.funder ? html`<blockquote>${c.funder} ${sourceLink(c)}</blockquote>` : ''}
    ${c.ours ? html`<p class="muted">Us: ${c.ours}</p>` : ''}`)}
  ${fit.to_do.length ? html`<h4>To prepare or find out first</h4><ul>${fit.to_do.map((x) => html`<li>${x}</li>`)}</ul>` : ''}`;

const doubtsOf = (d) => (d?.doubts?.length ? html`<ul class="findings">${d.doubts.map((x) => html`<li class="substantive">${x}</li>`)}</ul>` : '');

function grantCard(g, writer, ai) {
  const d = g.detail;
  return html`<article class="tile"><div class="panel-head"><h3><a href="#/grants/found/${String(g.id)}">${g.name}</a></h3>
      <div>${pill(d?.status)}</div></div>
    <p class="muted">${[d?.funder, g.country, d?.funding_kind && d.funding_kind !== 'unknown' && words(d.funding_kind)].filter(Boolean).join(' · ')}</p>
    ${facts([['Amount', range(g) || 'not found'], ['Closes', closes(g)], ['May we apply?', html`${pill(g.eligibility.outcome)} <span class="muted">${g.eligibility.summary}</span>`],
      ['Checked by a person', d?.last_verified_on ?? 'not yet']])}
    ${meter(d?.fit)}${d?.fit?.summary ? html`<p>${d.fit.summary}</p>` : ''}${doubtsOf(d)}
    ${d?.fit ? html`<details><summary>How it was weighed</summary>${weighed(d.fit)}</details>` : ''}
    <div class="inline-actions">${writer ? html`${button('start', 'Apply', { id: g.id }, 'small primary')}
        ${ai && g.source_url ? button('readOne', d?.fit ? 'Read again' : 'Read with AI', { id: g.id }) : ''}${button('dismiss', 'Dismiss', { id: g.id })}` : ''}
      ${sourceLink(g)}</div></article>`;
}

function grantStep(c) {
  if (c.submitted || c.awarded) return 4;
  if (c.preparing || c.approval) return 3;
  if (c.read) return 2;
  return c.found ? 2 : 1;
}

async function renderFound(host, nav, order = 'relevance') {
  const [{ items, total }, auto] = await Promise.all([
    api.get(`${G}/found`, { limit: 200, order: ORDERS[order] ? order : 'relevance' }), api.get(`${G}/autopilot`)]);
  const writer = can('fundraising.write');
  const busy = auto.work?.is_working;
  const ai = auto.ai.ready && !busy;
  const c = auto.counts;
  const filter = FILTERS.find(([k]) => k === view.filter) ?? FILTERS[0];
  const wanted = view.text.toLowerCase();
  const shown = items.filter(filter[2]).filter((g) => !wanted || JSON.stringify([g.name, g.detail?.funder, g.country, g.description]).toLowerCase().includes(wanted));
  const draw = () => renderFound(host, nav, order);
  const plan = autopilot(auto.plan, {
    url: `${G}/plan`, what: 'weigh what it finds against your company profile', last: auto.history, toBrief: grantBrief,
    fields: (brief) => [...searchFields(brief ?? auto.brief, auto.most, 'What are you looking for?'), prepareField(brief)],
  });
  const unread = items.filter((g) => FILTERS[5][2](g) && g.source_url).length;
  const missing = auto.ready.filter((x) => !x.done).length;
  show(host, html`${nav}
    ${stepBar(['Company profile', 'Find programmes', 'Choose', 'Write and approve', 'Submit and report'], !c.found && missing > 5 ? 0 : grantStep(c))}
    ${aiMissing(auto.ai)}${progress(auto.work, 'AI is reading funders\' pages', writer)}
    ${panel('Find grants with AI', html`<p>AI searches the web, opens each funder's own page and guidelines, and reads the amount, dates, conditions and what the
        application must contain. The platform checks the conditions against your company profile. AI only says how well it suits you.</p>
      ${writer ? html`<div class="inline-actions">${ai ? button('findAi', 'Find grants with AI', {}, 'primary') : ''}
        ${ai && unread ? button('readAll', `Read ${unread} already listed`) : ''}
        ${c.preparing || c.approval ? html`<a class="btn" href="#/grants/applications">Applications in progress: ${String(c.preparing + c.approval)}</a>` : ''}
        ${button('read', 'Paste a page')}${button('pdf', 'Read a PDF')}</div>` : ''}
      ${checklist(auto.ready, 'Company facts that decide whether you may apply')}${aiUse(auto.ai)}`)}
    ${writer ? plan.markup : ''}
    ${panel(`Programmes (${total})`, html`
      <div class="chips">${FILTERS.map(([k, label, test]) => button('filter', `${label} (${items.filter(test).length})`, { k }, k === filter[0] ? 'chip on' : 'chip'))}</div>
      <div class="chips">${Object.entries(ORDERS).map(([k, label]) => html`<a class="btn" href="#/grants/found/${k}" ${raw(k === order ? 'aria-current="true"' : '')}>${label}</a>`)}</div>
      <form class="find" role="search"><input name="text" type="search" aria-label="Search programmes" placeholder="Name, funder or country" value="${view.text}"></form>`)}
    ${shown.length ? html`<div class="cards">${shown.map((g) => grantCard(g, writer, ai))}</div>`
    : html`<p class="empty">${items.length ? 'None fits this filter.' : 'Nothing found yet. Let AI search, or read a page now.'}</p>`}
    <p class="hint">This covers the searches made, the listed sources and what people added, not every programme there is. "Suits us" and "May we apply" are
      separate: a programme that suits us may still be closed to us. Always compare the amount, dates and conditions with the official page.</p>`, {
    ...plan.actions,
    pdf,
    filter: ({ k }) => { view.filter = k; return draw(); },
    stop: busy ? stopWork(auto.work) : undefined,
    findAi: () => ask('Find grants with AI', [...searchFields(auto.brief, auto.most, 'What are you looking for?'), ...siteFields, prepareField()], async (v) => {
      await api.post(`${G}/find`, grantBrief(v));
      reload();
    }, 'Find them'),
    readAll: async () => {
      await api.post(`${G}/read`, {});
      reload();
    },
    readOne: async ({ id }) => {
      await api.post(`${G}/read`, { ids: [id] });
      reload();
    },
    read: () => ask('Read a funder\'s page', [
      { name: 'name', label: 'Programme', required: true },
      { name: 'source_url', label: 'Official page', type: 'url', required: true },
      { name: 'country', label: 'Funder\'s country', value: 'India' },
      { name: 'text', label: 'Paste the page\'s text', type: 'textarea', required: true, hint: 'For pages that need a sign-in. Public pages are read by Find grants with AI.' },
    ], async (v) => {
      await api.post(`${G}/found`, v);
      reload();
    }, 'Read'),
    start: ({ id }) => start(id),
    dismiss: async ({ id }) => {
      await api.post(`${G}/found/${id}/dismiss`);
      reload();
    },
  });
  host.querySelector('form.find').addEventListener('submit', (event) => {
    event.preventDefault();
    view.text = event.target.elements.text.value.trim();
    draw();
  });
  if (busy) followWork(host, auto.work);
}

const RULES = {
  country: ['Incorporated in one of', 'Countries, separated by commas'], state: ['Based in one of', 'States, separated by commas'],
  max_age_years: ['Company no older than', 'Years'], min_age_years: ['Company at least this old', 'Years'],
  dpiit: ['DPIIT recognised'], msme: ['Udyam (MSME) registered'], incubated: ['Incubated'],
  sector: ['Works in one of', 'Sectors, separated by commas'], stage: ['At one of these stages', 'idea, prototype, pilot, early_revenue, growth'],
  min_trl: ['TRL at least', '1 to 9'], max_trl: ['TRL at most', '1 to 9'],
  max_revenue: ['Revenue at most', 'INR'], min_revenue: ['Revenue at least', 'INR'],
  indian_ownership: ['Indian shareholding at least', 'Percent'], max_prior_support: ['Earlier public support at most', 'INR'],
  not_already_supported: ['Not already supported by', 'Programmes or funders, separated by commas'],
  partner: ['Needs a partner'], other: ['Another condition'],
};
const ruleValue = (r) => (Array.isArray(r.value) ? r.value.map(words).join(', ') : r.value ?? '');

async function renderProgramme(host, nav, id) {
  const url = `${G}/found/${id}`;
  const g = await api.get(url);
  const d = g.detail ?? {};
  const writer = can('fundraising.write');
  const act = async (promise) => {
    await promise;
    reload();
  };
  const e = g.eligibility;
  const rows = g.rules.map((r, i) => ({ ...r, check: e.checks[i] }));
  const person = (kind) => ['partner', 'other'].includes(kind);
  show(host, html`${nav}
    ${panel(html`${g.name} ${pill(d.status)}`, html`${facts([
      ['Funder', d.funder], ['Funder\'s country', g.country], ['Who it covers', d.jurisdiction], ['Kind', words(d.funding_kind)],
      ['Amount', range(g)], ['Matching contribution', d.matching], ['Opens', g.opens_on], ['Closes', closes(g)],
      ['Page read', sourceLink(g)], ['Apply at', sourceLink({ source_url: d.apply_url })], ['Guidelines', sourceLink({ source_url: d.guidelines_url })],
      ['Pays for', d.eligible_expenses], ['Does not pay for', d.excluded_expenses], ['Documents needed', d.required_documents], ['Contact', d.contact],
      ['Last checked', d.last_verified_on ? `${d.last_verified_on} by ${d.verified_by}` : pill('unverified')], ['How it was checked', d.evidence],
    ])}${doubtsOf(d)}`, writer ? html`<div class="inline-actions">${button('edit', 'Edit')}${g.source_url ? button('readOne', 'Read with AI') : ''}${button('verify', 'I checked this today')}${button('start', 'Apply', { id: g.id }, 'small primary')}</div>` : '')}
    ${panel(html`May we apply? ${pill(e.outcome)}`, html`<p>${e.summary}</p>
      ${e.disclosures.length ? html`<h3>Earlier support to disclose</h3><ul>${e.disclosures.map((x) => html`<li>${x}</li>`)}</ul>` : ''}
      ${table([
        ['Condition', (r) => html`${RULES[r.kind][0]} <strong>${ruleValue(r)}</strong>${r.is_mandatory ? '' : html` <span class="muted">(optional)</span>`}
          <div class="muted">${r.quote ? `“${r.quote}”` : ''} ${sourceLink(r)}</div>`],
        ['Us', (r) => html`${pill(r.check.finding)}<div class="muted">${r.check.reason}</div>`],
        ['Our statement', (r) => (r.check.fact ? html`<a href="#/company">${words(r.check.fact)}</a> ${pill(r.check.fact_verified ? 'verified' : 'unverified')}` : r.ruling_evidence)],
        ['Compared with the page', (r) => (r.confirmed_on ? `${r.confirmed_on} by ${r.confirmed_by}` : pill('unverified'))],
        ['', (r) => writer && html`<div class="inline-actions">${r.confirmed_on ? '' : button('confirm', 'Confirm', { id: r.id })}
          ${person(r.kind) ? button('ruling', 'Decide', { id: r.id }) : ''}${button('drop', 'Remove', { id: r.id })}</div>`],
      ], rows, 'No condition recorded yet. Add them from the funder\'s page.')}`, writer ? button('rule', 'Add condition') : '')}
    ${d.fit ? panel('How well it suits us', html`${meter(d.fit)}<p>${d.fit.summary}</p>${weighed(d.fit)}
      <p class="hint">AI chose the words, the platform did the arithmetic. It says nothing about whether we may apply.</p>`) : ''}
    ${d.asks?.sections?.length || d.asks?.criteria?.length ? panel('What the application must contain', html`${table([
      ['Part', (x) => x.title], ['In the funder\'s words', (x) => html`${x.asks} ${sourceLink(x)}`],
      ['Limit', (x) => (x.words ? `${x.words} words` : x.characters ? `${x.characters} characters` : '')],
    ], d.asks.sections, 'The page does not list the parts.')}
      ${d.asks.criteria.length ? html`<h3>How it is judged</h3><ul>${d.asks.criteria.map((x) => html`<li>${x.quote} ${sourceLink(x)}</li>`)}</ul>` : ''}`) : ''}
    ${panel('Relevance', html`<p>${`${g.assessment.score}/100`}</p><ul>${[...g.assessment.blockers, ...g.assessment.warnings].map((w) => html`<li>${w}</li>`)}</ul>`)}`, {
    start: ({ id: n }) => start(n),
    readOne: async () => {
      await api.post(`${G}/read`, { ids: [Number(id)] });
      toast('AI is reading the page. This takes about a minute.');
      window.location.hash = '#/grants/found';
    },
    edit: () => ask('Edit programme', clearable([
      { name: 'name', label: 'Programme', required: true, value: g.name },
      { name: 'funder', label: 'Funder', value: d.funder },
      { name: 'jurisdiction', label: 'Who it covers', value: d.jurisdiction, hint: 'For example: companies registered in India.' },
      { name: 'funding_kind', label: 'Kind of money', required: true, value: d.funding_kind ?? 'unknown', options: ['grant', 'equity', 'debt', 'reimbursement', 'subsidy', 'prize', 'mixed', 'unknown'] },
      { name: 'status', label: 'Now', required: true, value: d.status ?? 'unknown', options: ['open', 'forthcoming', 'closed', 'unknown'] },
      { name: 'currency', label: 'Currency', required: true, value: g.currency },
      { name: 'amount_min', label: 'Smallest amount', value: d.amount_min }, { name: 'amount_max', label: 'Largest amount', value: d.amount_max },
      { name: 'matching', label: 'What we must put in', value: d.matching },
      { name: 'opens_on', label: 'Opens', type: 'date', value: g.opens_on }, { name: 'closes_on', label: 'Closes', type: 'date', value: g.deadline },
      { name: 'is_rolling', label: 'Open all year', type: 'checkbox', value: g.is_rolling },
      { name: 'eligible_expenses', label: 'Pays for', type: 'textarea', value: d.eligible_expenses },
      { name: 'excluded_expenses', label: 'Does not pay for', type: 'textarea', value: d.excluded_expenses },
      { name: 'required_documents', label: 'Documents needed', type: 'textarea', value: d.required_documents },
      { name: 'apply_url', label: 'Apply at', type: 'url', value: d.apply_url }, { name: 'guidelines_url', label: 'Guidelines', type: 'url', value: d.guidelines_url },
      { name: 'contact', label: 'Contact', value: d.contact },
    ]), (v) => act(api.patch(url, v))),
    verify: () => ask('Checked against the official page', [{ name: 'evidence', label: 'What you compared', type: 'textarea', required: true, hint: 'For example: the amount, dates and conditions on the call page.' }],
      (v) => act(api.post(`${url}/verify`, v)), 'Record'),
    rule: () => ask('Add condition', [
      { name: 'kind', label: 'Condition', required: true, options: Object.entries(RULES).map(([k, [label]]) => [k, label]) },
      { name: 'value', label: 'Value', hint: 'Countries, years, INR or a TRL, depending on the condition. Leave empty for yes or no conditions.' },
      { name: 'quote', label: 'The funder\'s words', type: 'textarea', required: true },
      { name: 'is_mandatory', label: 'Every applicant must meet it', type: 'checkbox', value: true },
    ], (v) => act(api.post(`${url}/rules`, v)), 'Add'),
    confirm: ({ id: n }) => {
      const r = rows.find((x) => x.id === n);
      ask('Compare with the funder\'s page', [
        ...(RULES[r.kind][1] ? [{ name: 'value', label: RULES[r.kind][0], hint: RULES[r.kind][1], required: true, value: Array.isArray(r.value) ? r.value.join(', ') : r.value }] : []),
      ], (v) => act(api.post(`${url}/rules/${n}/confirm`, v)), 'It says this');
    },
    ruling: ({ id: n }) => ask('Do we meet it?', [
      { name: 'answer', label: 'Answer', required: true, options: [['yes', 'Yes, we meet it'], ['no', 'No']] },
      { name: 'evidence', label: 'How we know', type: 'textarea', required: true },
    ], (v) => act(api.post(`${url}/rules/${n}/ruling`, { is_met: v.answer === 'yes', evidence: v.evidence }))),
    drop: ({ id: n }) => ask('Remove condition', [{ name: 'reason', label: 'Why', required: true }], (v) => act(api.post(`${url}/rules/${n}/remove`, v)), 'Remove'),
  });
}

async function renderSources(host, nav) {
  const { items } = await api.get(`${G}/sources`);
  const writer = can('fundraising.write');
  show(host, html`${nav}${panel(`Where programmes are looked for (${items.length})`, table([
    ['Source', (s) => html`${s.name} ${sourceLink({ source_url: s.url })}<div class="muted">${words(s.country)} · ${s.kind}</div>`],
    ['Last read', (s) => s.last_read_at?.slice(0, 10)], ['Result', (s) => s.last_result],
    ['', (s) => (s.is_enabled ? 'on' : pill('paused'))],
    ['', (s) => writer && html`<div class="inline-actions">${button('read', 'Read now', { id: s.id })}${button('toggle', s.is_enabled ? 'Turn off' : 'Turn on', { id: s.id, on: !s.is_enabled })}</div>`],
  ], items), writer ? button('add', 'Add source', {}, 'primary') : '')}
    <p class="hint">Read weekly, a few pages at a time, and only where the site's robots.txt allows it. Being listed here does
      not mean Indian companies may apply; that is a condition on each programme.</p>`, {
    add: () => ask('Add source', [
      { name: 'name', label: 'Name', required: true }, { name: 'url', label: 'Address', type: 'url', required: true },
      { name: 'kind', label: 'Kind', required: true, value: 'site', options: [['site', 'A page that lists programmes'], ['feed', 'An RSS or Atom feed']] },
      { name: 'country', label: 'Funder\'s country', required: true, value: 'India' },
    ], async (v) => {
      await api.post(`${G}/sources`, v);
      reload();
    }),
    toggle: async ({ id, on }) => {
      await api.patch(`${G}/sources/${id}`, { is_enabled: on });
      reload();
    },
    read: async ({ id }) => {
      const r = await api.post(`${G}/sources/${id}/read`);
      toast(r.source.last_result, r.failed ? 'bad' : 'ok');
      reload();
    },
  });
}

const fields = (owners, a = {}) => [
  { name: 'programme', label: 'Programme', required: true, value: a.programme },
  { name: 'funder', label: 'Funder', required: true, value: a.funder },
  { name: 'source_url', label: 'Official page', type: 'url', required: true, value: a.source_url },
  { name: 'last_verified_on', label: 'Rules last checked on that page', type: 'date', value: a.last_verified_on },
  { name: 'closes_on', label: 'Closes on', type: 'date', value: a.closes_on },
  { name: 'amount_requested', label: 'Amount requested', value: a.amount_requested },
  { name: 'owner_id', label: 'Looked after by', options: owners, whole: true, value: a.owner_id },
  { name: 'project', label: 'ERPNext project it funds', value: a.project },
];

async function renderApplications(host, nav) {
  const [{ items }, { states }, owners] = await Promise.all([api.get(`${G}/applications`), api.get(`${G}/summary`), people()]);
  show(host, html`${nav}
    ${states.length ? panel('Pipeline', table([
      ['State', (s) => pill(s.state)], ['Count', (s) => String(s.count), 'num'],
      ['Requested', (s) => money(s.requested, s.currency), 'num'], ['Awarded', (s) => money(s.awarded, s.currency), 'num'],
    ], states)) : ''}
    ${panel('Applications', table([
      ['Programme', (a) => html`<a href="#/grants/applications/${String(a.id)}">${a.programme}</a><div class="muted">${a.funder}</div>`],
      ['State', (a) => pill(a.state)], ['Closes', (a) => a.closes_on],
      ['Conditions met', (a) => `${a.met} of ${a.conditions}`],
      ['Requested', (a) => a.amount_requested && money(a.amount_requested, a.currency), 'num'],
    ], items, 'No applications yet. Start one from a programme found, or add it here.'),
    can('fundraising.write') ? button('add', 'Add application', {}, 'primary') : '')}`, {
    add: () => ask('Add application', fields(owners), async (v) => {
      const made = await api.post(`${G}/applications`, v);
      window.location.hash = `#/grants/applications/${made.id}`;
    }),
  });
}

async function renderApplication(host, nav, id) {
  const url = `${G}/applications/${id}`;
  const [a, owners, w] = await Promise.all([api.get(url), people(), api.get(`${url}/writing`)]);
  const writer = can('fundraising.write');
  const draft = writer && a.state === 'preparing';
  const busy = w.work?.is_working;
  const ai = draft && w.ai.ready && !busy;
  const must = (w.review?.findings ?? []).filter((f) => f.level === 'blocking').length;
  const byHand = a.draft && !w.sections.length;
  const hints = Object.fromEntries((w.review?.evidence ?? []).map((e) => [e.requirement_id, e]));
  const at = { preparing: !w.sections.length && !a.draft ? 0 : a.gaps.length ? 1 : 2, pending_approval: 2, submitted: 3, clarification: 3 }[a.state] ?? 4;
  const write = async (body) => {
    await api.post(`${url}/write`, body);
    reload();
  };
  const awarded = writer && a.state === 'awarded';
  const send = async (method, path, body, done) => {
    await api[method](`${url}${path}`, body);
    if (done) toast(done);
    reload();
  };
  const form = (title, list, method, path) => ask(title, list, (v) => send(method, path, v));
  const cash = (v) => v && money(v, a.currency);

  const actions = html`<div class="inline-actions">
    ${writer ? button(a.state === 'preparing' ? 'edit' : 'owner', 'Edit') : ''}
    ${draft ? button('approval', 'Request approval', {}, 'small primary') : ''}
    ${writer && a.state === 'pending_approval' ? html`${button('reopen', 'Change it')}${button('submitted', 'Record submission', {}, 'small primary')}` : ''}
    ${writer && a.state === 'submitted' ? button('question', 'Funder asked something') : ''}
    ${writer && a.state === 'clarification' ? button('answer', 'We answered', {}, 'small primary') : ''}
    ${writer && ['submitted', 'clarification'].includes(a.state) ? button('outcome', 'Record outcome', {}, 'small primary') : ''}
    ${draft || (writer && a.state === 'pending_approval') ? button('withdraw', 'Withdraw') : ''}
    ${awarded ? button('close', 'Close') : ''}</div>`;

  const u = a.utilisation;
  show(host, html`${nav}
    ${['rejected', 'withdrawn'].includes(a.state) ? '' : stepBar(['Write', 'Fill the gaps', 'Approve', 'Submit', 'Outcome and money'], at)}
    ${draft ? aiMissing(w.ai) : ''}${progress(w.work, 'AI is writing the application', draft)}
    ${panel(html`${a.programme} ${pill(a.state)}`, html`${facts([
      ['Funder', a.funder], ['Official page', sourceLink(a)], ['Rules last checked', a.last_verified_on], ['Closes', a.closes_on],
      ['Requested', cash(a.amount_requested)], ['Awarded', cash(a.amount_awarded)], ['Agreement', a.agreement],
      ['Submitted', a.submitted_on], ['Reference', a.reference], ['Acknowledgement', a.acknowledgement],
      ['Looked after by', Object.fromEntries(owners)[a.owner_id]], ['ERPNext project', a.project], ['Outcome', a.outcome_note],
    ])}${a.gaps.length ? html`<h3>Before it can be approved</h3><ul class="gaps">${a.gaps.map((g) => html`<li>${g}</li>`)}</ul>` : ''}
    ${a.state === 'pending_approval' ? html`<p class="muted">Once approved, a person submits it on the funder's portal and records the acknowledgement here.</p>` : ''}`, actions)}
    ${panel('Conditions', html`${table([
      ['Condition', (r) => html`${r.text}${r.is_mandatory ? '' : html`<div class="muted">optional</div>`}`],
      ['How it is met', (r) => (r.evidence ? html`${r.evidence}<div class="muted">${r.met_by}</div>` : pill('not shown'))],
      ['', (r) => draft && html`<div class="inline-actions">${button('meet', r.evidence ? 'Change' : 'Show', { id: r.id })}${button('drop', 'Remove', { id: r.id })}</div>`],
    ], a.checklist, 'List the funder\'s conditions, in their words.')}
      ${draft && Object.keys(hints).length ? html`<h3>AI found possible evidence</h3>${Object.values(hints).map((e) => html`<div class="company">
        <p><b>${a.checklist.find((r) => r.id === e.requirement_id)?.text}</b></p>
        <p>${e.fact} <span class="muted">from ${e.from}</span> ${pill(e.verified ? 'verified' : 'unverified')}</p>${button('accept', 'This shows it', { id: e.requirement_id })}</div>`)}` : ''}`,
    draft ? button('condition', 'Add condition') : '')}
    ${panel('Budget', html`${table([
      ['Category', (b) => b.category], ['Budget', (b) => cash(b.budget), 'num'], ['Spent', (b) => cash(b.spent), 'num'], ['Left', (b) => cash(b.left), 'num'],
    ], u.lines, 'No budget yet.')}${a.amount_awarded ? facts([['Received', cash(u.received)], ['Spent', cash(u.spent)], ['Received and not spent', cash(u.unspent_of_received)]]) : ''}`,
    html`<div class="inline-actions">${draft ? button('budget', 'Set budget') : ''}${awarded ? button('expense', 'Record spending') : ''}</div>`)}
    ${a.amount_awarded ? panel('Milestones and instalments', table([
      ['Milestone', (m) => m.title], ['Due', (m) => m.due_on],
      ['Completed', (m) => m.completed_on && html`${m.completed_on}<div class="muted">${m.completion_evidence}</div>`],
      ['Instalment', (m) => cash(m.amount), 'num'],
      ['Received', (m) => m.received_on && html`${cash(m.received_amount)}<div class="muted">${m.received_on}, ${m.bank_reference}</div>`, 'num'],
      ['', (m) => awarded && html`<div class="inline-actions">${m.completed_on ? '' : button('complete', 'Complete', { id: m.id })}
        ${m.received_on ? '' : button('received', 'Money received', { id: m.id })}</div>`],
    ], a.milestones, 'None yet.'), awarded ? button('milestone', 'Add milestone') : '') : ''}
    ${a.expenses.length ? panel('Spending', table([
      ['Date', (e) => e.spent_on], ['Document', (e) => e.document], ['Category', (e) => u.lines.find((l) => l.id === e.budget_line_id)?.category],
      ['Amount', (e) => cash(e.amount), 'num'], ['Recorded by', (e) => e.recorded_by],
    ], a.expenses)) : ''}
    ${panel('Application text', html`
      ${draft && !a.draft && !busy ? html`<p>AI writes each part the funder asks for, only from your company profile, verified statements and this page.
        Whatever nobody has recorded becomes a question to you. A second AI pass then looks for reasons to reject it, and the weak parts are written again.</p>` : ''}
      ${w.sections.length ? html`${w.review && !w.is_checked ? html`<p class="hint">Changed since the last check. Press Check again to have the whole text checked.</p>` : ''}
        ${w.is_checked && draft ? html`<p class="hint">${must ? `${must} ${must === 1 ? 'thing' : 'things'} in the text to fix before approval.` : 'Checked: nothing in the text blocks approval.'}</p>` : ''}
        ${w.criteria.length ? html`<details><summary>What it is judged by</summary><ul>${w.criteria.map((c) => html`<li>${c.quote}</li>`)}</ul></details>` : ''}
        ${sections(w.sections, w.is_checked ? w.review.findings : w.review?.findings.filter((f) => f.by === 'ai'), draft && !busy, w.ai.ready)}`
    : a.draft ? html`<pre class="output">${a.draft}</pre>` : html`<p class="empty">Not written yet.</p>`}`,
    html`<div class="inline-actions">${a.draft ? button('pack', 'PDF') : ''}
      ${ai && !byHand ? html`${w.sections.length ? button('again', 'Write AI parts afresh') : ''}${button('writeAi', w.sections.length ? 'Check again' : 'Write with AI', {}, w.sections.length ? 'small' : 'primary')}` : ''}
      ${draft && !busy ? html`${a.draft ? '' : button('prepare', 'Simple outline')}${w.sections.length ? '' : button('write', a.draft ? 'Edit text' : 'Write by hand')}
        ${a.draft ? button('clear', 'Start over') : ''}` : ''}</div>`)}`, {
    stop: busy ? stopWork(w.work) : undefined,
    writeAi: () => write({}),
    again: () => write({ again: true }),
    pack: () => download(`${url}/pack.pdf`, `${a.programme.slice(0, 80)}.pdf`),
    clear: () => ask('Start the text over', [{ name: 'sure', label: 'Delete the whole text, your own wording included', type: 'checkbox' }], async (v) => {
      if (!v.sure) throw new Error('Tick the box to delete it');
      await send('patch', '', { draft: null });
    }, 'Delete it'),
    accept: ({ id: rid }) => send('post', '/evidence', { requirement_ids: [rid] }),
    ...sectionActions(w.sections, (key, text) => send('put', `/sections/${key}`, { text }), write),
    edit: () => form('Edit application', clearable(fields(owners, a)), 'patch', ''),
    owner: () => form('Edit application', clearable(fields(owners, a).filter((f) => ['owner_id', 'project'].includes(f.name))), 'patch', ''),
    condition: () => form('Add condition', [
      { name: 'text', label: 'In the funder\'s words', type: 'textarea', required: true },
      { name: 'is_mandatory', label: 'Mandatory', type: 'checkbox', value: true },
    ], 'post', '/requirements'),
    meet: ({ id: rid }) => {
      const r = a.checklist.find((x) => x.id === rid);
      form(r.text, [{ name: 'evidence', label: 'How we meet it, and where the proof is', type: 'textarea', value: r.evidence, clear: true }], 'put', `/requirements/${rid}`);
    },
    drop: ({ id: rid }) => send('del', `/requirements/${rid}`),
    budget: () => ask('Budget', [{
      name: 'lines', label: 'One line for each category: name, then the amount', type: 'textarea', required: true,
      value: a.budget.map((b) => `${b.category} ${b.amount}`).join('\n'), hint: 'For example: Prototype parts 1500000',
    }], (v) => send('put', '/budget', { lines: v.lines.split('\n').filter((l) => l.trim()).map((line) => {
      const match = /^(.*\S)\s+([\d,.]+)\s*$/.exec(line);
      if (!match) throw new Error(`"${line.trim()}" needs a name and an amount`);
      return { category: match[1], amount: match[2].replaceAll(',', '') };
    }) })),
    prepare: () => send('post', '/draft'),
    write: () => form('Application text', [{ name: 'draft', label: 'Text', type: 'textarea', value: a.draft, clear: true }], 'patch', ''),
    approval: () => send('post', '/request-approval', undefined, 'Sent for approval'),
    reopen: () => send('post', '/reopen'),
    submitted: () => form('Record submission', [
      { name: 'submitted_on', label: 'Submitted on', type: 'date', required: true, value: today() },
      { name: 'reference', label: 'Application number', required: true },
      { name: 'acknowledgement', label: 'Acknowledgement, and where it is filed', type: 'textarea', required: true },
    ], 'post', '/submission'),
    question: () => form('What the funder asked', [
      { name: 'question', label: 'Question', type: 'textarea', required: true }, { name: 'answer_by', label: 'Answer by', type: 'date' },
    ], 'post', '/questions'),
    answer: () => form('What we answered', [{ name: 'answer', label: 'Answer', type: 'textarea', required: true }], 'post', '/answers'),
    outcome: () => form('Outcome', [
      { name: 'outcome', label: 'Outcome', required: true, options: ['awarded', 'rejected', 'withdrawn'] },
      { name: 'note', label: 'What the funder said', type: 'textarea', required: true },
      { name: 'amount_awarded', label: 'Amount awarded' }, { name: 'agreement', label: 'Where the agreement is filed' },
    ], 'post', '/outcome'),
    withdraw: () => ask('Withdraw this application', [{ name: 'note', label: 'Reason', required: true }],
      (v) => send('post', '/outcome', { ...v, outcome: 'withdrawn' })),
    close: () => form('Close this grant', [{ name: 'note', label: 'How the funder accepted the final report', required: true }], 'post', '/close'),
    milestone: () => form('Add milestone', [
      { name: 'title', label: 'Milestone or report', required: true }, { name: 'due_on', label: 'Due on', type: 'date', required: true },
      { name: 'amount', label: 'Instalment paid for it' },
    ], 'post', '/milestones'),
    complete: ({ id: mid }) => form('Complete milestone', [
      { name: 'evidence', label: 'Evidence', type: 'textarea', required: true },
      { name: 'completed_on', label: 'Completed on', type: 'date', required: true, value: today() },
    ], 'post', `/milestones/${mid}/complete`),
    received: ({ id: mid }) => form('Money received', [
      { name: 'amount', label: 'Amount', required: true, value: a.milestones.find((m) => m.id === mid).amount },
      { name: 'received_on', label: 'Date', type: 'date', required: true, value: today() },
      { name: 'bank_reference', label: 'Bank reference', required: true, hint: 'The ledger entry itself is made in ERPNext.' },
    ], 'post', `/milestones/${mid}/received`),
    expense: () => form('Record spending', [
      { name: 'budget_line_id', label: 'Category', required: true, whole: true, options: u.lines.map((l) => [l.id, `${l.category} (${l.left} left)`]) },
      { name: 'amount', label: 'Amount', required: true }, { name: 'spent_on', label: 'Date', type: 'date', required: true, value: today() },
      { name: 'document', label: 'Purchase invoice number', required: true, hint: 'Each invoice can be charged once.' },
    ], 'post', '/expenses'),
  });
  if (busy) followWork(host, w.work);
}
