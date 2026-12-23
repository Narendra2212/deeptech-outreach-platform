/* Fundraising: rounds, investors, messages and the data room. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import {
  basisFields, clearable, EMAIL_HINT, importCsv, mayApprove, draftMessage, messageList, replyActions, replyFields, sourceFields, timeline,
} from '../outreach.js';
import {
  ask, button, can, download, facts, html, panel, people, pill, reload, show, sourceLink, subtabs, table, words,
} from '../ui.js';

const F = '/api/fundraising';
const TABS = ['rounds', 'investors', 'messages', 'data_room'];
const STAGES = ['discovered', 'research', 'qualified', 'prioritised', 'intro_requested', 'ready_to_contact', 'contacted', 'engaged', 'meeting', 'diligence', 'partner_meeting', 'negotiation', 'term_sheet', 'soft_circle', 'committed', 'documentation', 'closed'];
// Set by recording the money, not by hand.
const MONEY_STAGES = ['soft_circle', 'committed', 'documentation', 'closed'];
const PURPOSES = [['introduction', 'First contact'], ['introduced', 'After someone introduced us'], ['warm_intro_request', 'Ask someone to introduce us'],
  ['deck', 'Send the pitch deck'], ['funding_enquiry', 'Funding enquiry'], ['meeting_request', 'Ask for a meeting'], ['follow_up', 'Follow-up'],
  ['post_meeting', 'Thank you after a meeting'], ['update', 'Investor update'], ['diligence_response', 'Answer a due diligence request'],
  ['clarification', 'Clarify something'], ['negotiation', 'Discuss terms']];
const INSTRUMENTS = [['equity', 'Equity'], ['ccps', 'CCPS'], ['ccd', 'CCD'], ['safe', 'SAFE'], ['convertible_note', 'Convertible note'], ['debt', 'Debt'], ['undecided', 'Not decided']];
const FUNDING = ['pre_seed', 'seed', 'series_a', 'series_b', 'series_c', 'growth', 'late_stage'];

export async function renderFundraising(host, [tab = 'rounds', id] = []) {
  const nav = html`<h1>Fundraising</h1>${subtabs('fundraising', TABS, tab === 'targets' ? 'rounds' : tab)}`;
  const screens = {
    rounds: id ? renderRound : renderRounds,
    investors: id ? renderFirm : renderFirms,
    targets: renderTarget,
    messages: renderMessages,
    data_room: renderDataRoom,
  };
  await (screens[tab] ?? renderRounds)(host, nav, id);
}

async function change(method, path, body, done) {
  const result = await api[method](`${F}${path}`, body);
  if (done) toast(done);
  reload();
  return result;
}
const form = (title, fields, method, path, label) => ask(title, fields, (v) => change(method, path, v), label);
const link = (kind, id, text) => html`<a href="#/fundraising/${kind}/${String(id)}">${text}</a>`;
const list = (text) => (text ?? '').split(',').map((x) => x.trim()).filter(Boolean);
const day = (value) => value?.slice(0, 10);

/* -- rounds --------------------------------------------------------------------- */

const roundFields = (r = {}) => [
  { name: 'name', label: 'Name', required: true, value: r.name },
  { name: 'stage', label: 'Stage', required: true, options: FUNDING, value: r.stage ?? 'seed' },
  { name: 'target_amount', label: 'Amount being raised', value: r.target_amount },
  { name: 'minimum_check', label: 'Smallest investment we would take', value: r.minimum_check },
  { name: 'maximum_check', label: 'Largest', value: r.maximum_check },
  { name: 'sectors', label: 'Our sectors, separated by commas', value: r.sectors?.join(', '), hint: 'Used to find and score investors, for example robotics, drones.' },
  { name: 'country', label: 'Country', value: r.country ?? 'India' },
  { name: 'thesis', label: 'Why now', type: 'textarea', value: r.thesis },
  { name: 'use_of_funds', label: 'Use of funds', type: 'textarea', value: r.use_of_funds?.map((u) => `${u.purpose}: ${u.amount}`).join('\n'), hint: 'One per line, for example Certification: 2500000' },
  { name: 'instrument', label: 'Instrument', options: INSTRUMENTS, value: r.instrument },
  { name: 'valuation_assumption', label: 'Valuation we assume', value: r.valuation_assumption },
  { name: 'valuation_basis', label: 'What that rests on', value: r.valuation_basis },
  { name: 'terms', label: 'Terms we would propose', type: 'textarea', value: r.terms },
];
const uses = (text) => (text ?? '').split('\n').map((x) => x.trim()).filter(Boolean).map((line) => {
  const at = line.lastIndexOf(':');
  if (at < 1) throw new Error(`Write "${line}" as purpose: amount`);
  return { purpose: line.slice(0, at).trim(), amount: line.slice(at + 1).replaceAll(',', '').trim() };
});
const roundValues = (v) => ({ ...v, sectors: list(v.sectors), use_of_funds: uses(v.use_of_funds) });

async function renderRounds(host, nav) {
  const { items } = await api.get(`${F}/rounds`);
  show(host, html`${nav}${panel('Rounds', table([
    ['Round', (r) => link('rounds', r.id, r.name)], ['Stage', (r) => words(r.stage)], ['State', (r) => pill(r.status)],
    ['Raising', (r) => r.target_amount && money(r.target_amount, r.currency), 'num'],
    ['Opened', (r) => r.opened_on], ['Closed', (r) => r.closed_on],
  ], items, 'No rounds yet.'), can('fundraising.write') ? button('add', 'Add round', {}, 'primary') : '')}`, {
    add: () => ask('Add round', roundFields(), async (v) => {
      const made = await api.post(`${F}/rounds`, roundValues(v));
      window.location.hash = `#/fundraising/rounds/${made.id}`;
    }),
  });
}

const ROUND_MOVES = { planning: ['active', 'closed'], active: ['paused', 'closed'], paused: ['active', 'closed'], closed: [] };

async function renderRound(host, nav, id) {
  const [r, p, targets, commitments] = await Promise.all([
    api.get(`${F}/rounds/${id}`), api.get(`${F}/rounds/${id}/progress`),
    api.get(`${F}/rounds/${id}/targets`), api.get(`${F}/rounds/${id}/commitments`),
  ]);
  const writer = can('fundraising.write');
  const cash = (v) => v && money(v, r.currency);
  const names = targets.items.map((t) => [t.id, t.name]);
  const a = p.analytics;
  show(host, html`${nav}
    ${panel(html`${r.name} ${pill(r.status)}`, facts([
      ['Stage', words(r.stage)], ['Raising', cash(r.target_amount)], ['Investment size', [cash(r.minimum_check), cash(r.maximum_check)].filter(Boolean).join(' to ')],
      ['Sectors', r.sectors?.join(', ')], ['Country', r.country], ['Instrument', Object.fromEntries(INSTRUMENTS)[r.instrument]],
      ['Valuation we assume', r.valuation_assumption && html`${cash(r.valuation_assumption)}<div class="muted">${r.valuation_basis}</div>`],
      ['Use of funds', r.use_of_funds?.length ? r.use_of_funds.map((u) => html`<div>${u.purpose}: ${cash(u.amount)}</div>`) : ''],
      ['Terms we would propose', r.terms], ['Why now', r.thesis],
    ]), writer ? html`<div class="inline-actions">${button('edit', 'Edit')}
      ${ROUND_MOVES[r.status].map((s) => button('move', `Mark ${s}`, { status: s }, s === 'active' ? 'small primary' : 'small'))}</div>` : '')}
    <div class="grid cols-3">${[
      ['Asked for', cash(p.amount_requested), 'from investors who have not passed'],
      ['Verbal interest', cash(p.amounts.verbal_interest), 'does not count'],
      ['Soft circles', cash(p.amounts.soft_circles), 'does not count'],
      ['Hard commitments', cash(p.amounts.hard_commitments), 'in writing, not signed'],
      ['Signed', cash(p.hard_committed), p.hard_pct ? `${(Number(p.hard_pct) * 100).toFixed(1)}% of the round` : 'counts towards the round'],
      ['Received', cash(p.received), 'with a bank reference'],
      ['Investors', String(p.total_targets), `${p.active_targets} active, ${p.passed} passed`],
      ['Written to', String(a.written_to), `${a.answered} answered`],
      ['Days to a meeting', a.median_days_to_meeting === null ? '—' : String(a.median_days_to_meeting), 'median, from first contact'],
    ].map(([label, value, sub]) => html`<div class="metric"><div class="label">${label}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`)}</div>
    <div class="spaced"></div>
    ${panel('Investors in this round', table([
      ['Investor', (t) => link('targets', t.id, t.name)], ['Stage', (t) => pill(t.stage)],
      ['Fit', (t) => t.fit_score !== null && String(t.fit_score), 'num'],
      ['Asked for', (t) => t.amount_requested && cash(t.amount_requested), 'num'], ['Next step', (t) => day(t.next_action_at)], ['Note', (t) => t.owner_note],
    ], targets.items, 'None yet. Find investors, import a list, or add one from Investors.'), writer ? html`<div class="inline-actions">
      ${button('find', 'Find investors')}${button('import', 'Import CSV')}${button('rank', 'Score all')}
      ${button('addTarget', 'Add investor', {}, 'primary')}</div>` : '')}
    ${panel('How far they got', table([
      ['Reached', (s) => words(s.stage)], ['Investors', (s) => String(s.reached), 'num'],
    ], funnel(a.funnel)))}
    ${a.passed_reasons.length ? panel('Why investors passed', html`<ul class="plain">${a.passed_reasons.map((x) => html`<li>${x}</li>`)}</ul>`) : ''}
    ${panel('Commitments', table([
      ['Investor', (c) => c.investor_name], ['Amount', (c) => money(c.amount, c.currency), 'num'], ['State', (c) => pill(c.status)],
      ['Proof', (c) => [c.agreement, c.bank_reference].filter(Boolean).join('; ')],
      ['', (c) => writer && html`<div class="inline-actions">
        ${c.status === 'verbal' ? button('commit', 'Soft circle', { id: c.id, status: 'soft_circled' }) : ''}
        ${['soft_circled', 'verbal'].includes(c.status) ? button('commit', 'Committed in writing', { id: c.id, status: 'hard' }) : ''}
        ${['soft_circled', 'verbal', 'hard'].includes(c.status) ? button('commit', 'Signed', { id: c.id, status: 'signed' }, 'small primary') : ''}
        ${c.status === 'signed' ? button('commit', 'Money received', { id: c.id, status: 'wired' }, 'small primary') : ''}
        ${['wired', 'withdrawn'].includes(c.status) ? '' : button('commit', 'Withdrawn', { id: c.id, status: 'withdrawn' })}</div>`],
    ], commitments.items, 'None yet.'), writer && r.status !== 'closed' ? button('addCommitment', 'Add commitment') : '')}`, {
    edit: () => ask('Edit round', clearable(roundFields(r)).map((f) => (f.name === 'sectors' ? { ...f, clear: false } : f)),
      (v) => change('patch', `/rounds/${id}`, roundValues(v))),
    move: ({ status }) => (status === 'closed'
      ? ask('Close this round', [{ name: 'reason', label: 'How it ended', required: true }], (v) => change('post', `/rounds/${id}/status`, { ...v, status }))
      : change('post', `/rounds/${id}/status`, { status })),
    find: async () => {
      const f = await api.post(`${F}/rounds/${id}/discover`);
      toast(`${f.created.length} firms added, unverified. ${f.errors.length ? `${f.errors.length} searches failed.` : ''}`, f.errors.length ? 'bad' : 'ok');
      reload();
    },
    rank: async () => {
      const { scored } = await api.post(`${F}/rounds/${id}/rank`);
      toast(`${scored} scored`);
      reload();
    },
    import: () => importInvestors({ round_id: Number(id) }),
    addTarget: async () => {
      const { items } = await api.get(`${F}/investors`, { limit: 500 });
      const held = new Set(targets.items.map((t) => t.firm_id));
      const free = items.filter((f) => !held.has(f.id));
      if (!free.length) {
        window.location.hash = '#/fundraising/investors';
        toast('Add the investor here first');
        return;
      }
      form('Add investor to the round', [
        { name: 'firm_id', label: 'Investor', required: true, whole: true, options: free.map((f) => [f.id, f.name]) },
        { name: 'owner_note', label: 'Note' },
      ], 'post', `/rounds/${id}/targets`);
    },
    addCommitment: () => form('Add commitment', [
      { name: 'investor_name', label: 'Investor', required: true }, { name: 'amount', label: 'Amount', required: true },
      { name: 'target_id', label: 'In the pipeline as', options: names, whole: true },
      { name: 'status', label: 'How firm', required: true, value: 'verbal', options: [['verbal', 'They said they are interested'], ['soft_circled', 'They expect to take part']] }, { name: 'note', label: 'Note' },
    ], 'post', `/rounds/${id}/commitments`),
    commit: ({ id: cid, status }) => ask(`Mark ${words(status)}`, [
      { name: 'evidence', required: true, label: { soft_circled: 'What they said, and when', hard: 'Where the written commitment is', signed: 'Where the signed agreement is filed', wired: 'Bank reference', withdrawn: 'Reason' }[status] },
      ...(['hard', 'signed'].includes(status) ? [{ name: 'amount', label: 'Amount, if different' }] : []),
    ], (v) => change('post', `/commitments/${cid}/status`, { ...v, status })),
  });
}

const funnel = (counts) => (Array.isArray(counts) ? counts : Object.entries(counts).map(([stage, reached]) => ({ stage, reached })));

const importInvestors = (extra) => importCsv(`${F}/investors/imports`, extra, (d) => `${d.firms} firms and ${d.people} people added`);

/* -- investors ------------------------------------------------------------------------ */

const firmFields = (f = {}) => [
  { name: 'name', label: 'Name', required: true, value: f.name },
  { name: 'investor_type', label: 'Type', required: true, value: f.investor_type ?? 'vc', options: ['vc', 'corporate_vc', 'angel', 'angel_network', 'family_office', 'accelerator', 'government_fund', 'private_equity', 'unknown'] },
  { name: 'website', label: 'Website', value: f.website }, { name: 'headquarters', label: 'Based in', value: f.headquarters },
  { name: 'description', label: 'Notes', type: 'textarea', value: f.description }, ...sourceFields(f),
];

async function renderFirms(host, nav) {
  const { items, total } = await api.get(`${F}/investors`, { limit: 500 });
  show(host, html`${nav}${panel(`Investors (${total})`, table([
    ['Name', (f) => link('investors', f.id, f.name)], ['Type', (f) => words(f.investor_type)], ['Based in', (f) => f.headquarters],
    ['Confidence', (f) => pill(f.confidence)], ['', sourceLink],
  ], items, 'No investors yet.'), can('fundraising.write') ? html`<div class="inline-actions">${button('import', 'Import CSV')}
    ${button('add', 'Add investor', {}, 'primary')}</div>` : '')}
    <p class="hint">An import needs a "firm" column. It can also have person, title, email, website, type, headquarters,
      sectors, stages, geographies, cheque_min, cheque_max, thesis, portfolio, linkedin, source_url and evidence.</p>`, {
    import: () => importInvestors({}),
    add: () => ask('Add investor', [...firmFields(), { name: 'allow_similar', label: 'Add even if a similar name exists', type: 'checkbox' }], async (v) => {
      const made = await api.post(`${F}/investors`, v);
      window.location.hash = `#/fundraising/investors/${made.id}`;
    }),
  });
}

const personFields = (p = {}) => [
  { name: 'full_name', label: 'Name', required: true, value: p.full_name }, { name: 'title', label: 'Job title', value: p.title },
  { name: 'city', label: 'City', value: p.city },
  { name: 'work_email', label: 'Work email', type: 'email', value: p.work_email, hint: EMAIL_HINT },
  { name: 'linkedin_url', label: 'LinkedIn page', type: 'url', value: p.linkedin_url },
  ...basisFields(p), ...sourceFields(p).filter((f) => f.name !== 'confidence'),
];

const FACTS = [['sectors', 'Sectors'], ['stages', 'Stages'], ['geographies', 'Places'], ['cheque_min', 'Smallest investment'], ['cheque_max', 'Largest investment'], ['portfolio', 'Companies they own part of'], ['thesis', 'What they say they look for'], ['related_portfolio', 'Related companies they back'], ['strategic_value', 'What they bring besides money'], ['last_investment_on', 'Last known investment, year-month-day'], ['contact_route', 'How they prefer to be approached'], ['application_process', 'How to apply']];
const factText = (f) => (Array.isArray(f.value) ? f.value.map(words).join(', ') : f.value);
const factTable = (known, writer) => table([
  ['Fact', (f) => Object.fromEntries(FACTS)[f.field] ?? words(f.field)], ['Value', factText],
  ['Checked', (f) => pill(f.is_verified ? 'verified' : 'unverified')],
  ['Source', (f) => html`${sourceLink(f)}<div class="muted">${f.excerpt}</div>`],
  ['', (f) => writer && !f.is_verified && html`<div class="inline-actions">${button('judge', 'Correct', { id: f.id, verified: true })}${button('judge', 'Wrong', { id: f.id, verified: false })}</div>`],
], known, 'Nothing recorded about what they invest in.');
const judge = ({ id, verified }) => change('post', `/facts/${id}/judge`, { verified });

const peopleTable = (people, buttons) => table([
  ['Name', (p) => html`${p.full_name}<div class="muted">${p.title}</div>`],
  ['Email', (p) => html`${p.work_email} ${p.email_invalid_at ? pill('bounced') : ''}`],
  ['Basis', (p) => words(p.lawful_basis)], ['', buttons],
], people, 'Nobody recorded.');

async function renderFirm(host, nav, id) {
  const f = await api.get(`${F}/investors/${id}`);
  const writer = can('fundraising.write');
  show(host, html`${nav}
    ${panel(f.name, facts([
      ['Type', words(f.investor_type)], ['Website', f.website], ['Based in', f.headquarters], ['Confidence', pill(f.confidence)],
      ['Last checked', f.last_verified_on], ['Source', sourceLink(f)], ['Evidence', f.evidence], ['Notes', f.description],
    ]), writer ? html`<div class="inline-actions">${f.website ? button('research', 'Read their website') : ''}${button('edit', 'Edit')}</div>` : '')}
    ${panel('What they invest in', factTable(f.facts, writer), writer ? button('fact', 'Add fact') : '')}
    ${panel('People', peopleTable(f.people, (p) => writer && button('person', 'Edit', { id: p.id })), writer ? button('person', 'Add person') : '')}
    ${panel('Rounds', table([['Round', (t) => link('targets', t.id, t.round_name)], ['Stage', (t) => pill(t.stage)], ['Fit', (t) => t.fit_score !== null && String(t.fit_score), 'num']], f.targets, 'Not in a round.'))}
    ${panel('Timeline', timeline(f.timeline))}`, {
    judge,
    research: async () => {
      const r = await api.post(`${F}/investors/${id}/research`);
      toast(`${r.pages.length} pages read. ${r.facts_added.length} facts to check, ${r.emails.length} addresses found.`);
      reload();
    },
    edit: () => form('Edit investor', clearable(firmFields(f)), 'patch', `/investors/${id}`),
    fact: () => form('Add fact', [
      { name: 'field', label: 'Fact', required: true, options: FACTS },
      { name: 'value', label: 'Value', required: true, hint: 'Separate several with commas. Stages are written like seed, series a.' },
      { name: 'source_url', label: 'Source link', type: 'url', required: true }, { name: 'excerpt', label: 'What the source says' },
    ], 'post', `/investors/${id}/facts`),
    person: ({ id: pid }) => {
      const p = f.people.find((x) => x.id === pid);
      form(p ? 'Edit person' : 'Add person', p ? clearable(personFields(p)) : personFields(), p ? 'patch' : 'post', p ? `/people/${pid}` : `/investors/${id}/people`);
    },
  });
}

/* -- one investor in one round ----------------------------------------------------------- */

async function renderTarget(host, nav, id) {
  const b = await api.get(`${F}/targets/${id}`);
  const { target: t, firm } = b;
  const writer = can('fundraising.write') && !t.is_terminal;
  const owners = await people();
  const next = STAGES[STAGES.indexOf(t.stage) + 1];
  const name = firm?.name ?? b.people[0]?.full_name ?? 'Investor';
  const url = `/targets/${id}`;
  const utc = (v) => new Date(v).toISOString();
  show(host, html`${nav}
    ${panel(html`${name} ${pill(t.stage)}`, html`${facts([
      ['Round', link('rounds', t.round_id, b.round.name)], ['Investor', firm && link('investors', firm.id, firm.name)],
      ['Fit', t.fit_score !== null && String(t.fit_score)], ['Asked for', t.amount_requested && money(t.amount_requested, b.round.currency)],
      ['Investor owner', owners.find(([o]) => o === t.owner_id)?.[1]], ['Next step', day(t.next_action_at)], ['Note', t.owner_note],
    ])}${t.fit_rationale ? html`<p class="pre muted">${t.fit_rationale}</p>` : ''}
    ${b.gaps.length ? html`<h3>Missing</h3><ul class="gaps">${b.gaps.map((g) => html`<li>${g}</li>`)}</ul>` : ''}`,
    writer ? html`<div class="inline-actions">${button('score', 'Score fit')}${button('plan', 'Edit')}
      ${next && !MONEY_STAGES.includes(next) ? button('move', `Mark ${words(next)}`, { to_stage: next }, 'small primary') : ''}
      ${button('jump', 'Other stage')}${t.stage === 'nurture' ? '' : button('nurture', 'Not now')}${button('passed', 'Passed')}</div>` : '')}
    ${panel('What they invest in', factTable(b.facts, writer))}
    ${panel('People', peopleTable(b.people, (p) => writer && html`<div class="inline-actions">
      ${p.work_email ? button('write', 'Write', { id: p.id }) : ''}${p.linkedin_url ? button('linkedin', 'LinkedIn task', { id: p.id }) : ''}${button('reply', 'Log reply', { id: p.id })}</div>`),
    firm ? link('investors', firm.id, 'Edit people') : '')}
    ${panel('Introductions', table([
      ['Through', (i) => html`${i.connector_name}<div class="muted">${i.relationship_note}</div>`],
      ['State', (i) => (i.introduced_at ? 'introduced' : i.declined_at ? 'did not introduce' : i.requested_at ? 'asked' : 'not asked')],
      ['', (i) => writer && !i.introduced_at && !i.declined_at && html`<div class="inline-actions">
        ${i.requested_at ? '' : button('askIntro', 'Ask them', { id: i.id })}${button('intro', 'Record answer', { id: i.id })}</div>`],
    ], b.introductions, 'None.'), writer ? button('addIntro', 'Add introduction') : '')}
    ${panel('Meetings', table([
      ['When', (m) => `${dateTime(m.starts_at)} UTC`], ['Meeting', (m) => html`${m.title}<div class="muted">${m.location}</div>`],
      ['Outcome', (m) => m.outcome_note && html`<div class="pre">${m.outcome_note}</div>`],
      ['', (m) => can('fundraising.write') && !m.outcome_note && button('outcome', 'Record outcome', { id: m.id })],
    ], b.meetings, 'None.'), writer ? button('meeting', 'Schedule meeting') : '')}
    ${panel('Due diligence', table([
      ['Asked for', (d) => html`${d.item}<div class="muted">${words(d.category)}</div>`], ['Due', (d) => html`${day(d.due_at)} ${d.is_overdue ? pill('overdue') : ''}`],
      ['Provided', (d) => d.provided_at && html`${day(d.provided_at)}<div class="muted">${d.artifact_uri}</div>`],
      ['', (d) => can('fundraising.write') && !d.provided_at && button('provide', 'Provided', { id: d.id })],
    ], b.diligence, 'Nothing asked for.'), writer ? button('diligence', 'Add request') : '')}
    ${panel('Messages', table([
      ['Subject', (m) => m.subject], ['To', (m) => m.recipient_address], ['State', (m) => pill(m.state)],
    ], b.messages, 'None.'), html`<a href="#/fundraising/messages">All messages</a>`)}
    ${panel('Timeline', timeline(b.timeline, writer), writer ? button('note', 'Add note') : '')}
    ${panel('Stages', html`<ul class="plain">${b.history.map((h) => html`<li><span class="muted">${dateTime(h.occurred_at)} · ${h.actor}</span>
      ${words(h.from_stage)} to ${words(h.to_stage)} <span class="muted">${h.reason}</span></li>`)}</ul>`)}`, {
    judge,
    score: () => change('post', `${url}/score`),
    move: (v) => change('post', `${url}/transition`, v),
    jump: () => form('Move to another stage', [
      { name: 'to_stage', label: 'Stage', required: true, options: STAGES.filter((s) => s !== t.stage) },
      { name: 'reason', label: 'Why' }, { name: 'allow_regression', label: 'This is a step back', type: 'checkbox' },
    ], 'post', `${url}/transition`),
    plan: () => form('Edit', clearable([
      { name: 'amount_requested', label: 'Amount we are asking them for', value: t.amount_requested },
      { name: 'owner_id', label: 'Investor owner', options: owners, whole: true, value: t.owner_id },
      { name: 'priority', label: 'Priority, 0 to 100', type: 'number', whole: true, required: true, value: t.priority },
      { name: 'owner_note', label: 'Note', type: 'textarea', value: t.owner_note },
    ]), 'patch', url),
    nurture: () => ask('Keep in touch, not now', [{ name: 'reason', label: 'Why, and when to try again', required: true }], (v) => change('post', `${url}/transition`, { ...v, to_stage: 'nurture' })),
    passed: () => ask('They passed', [{ name: 'reason', label: 'Their reason', required: true }], (v) => change('post', `${url}/transition`, { ...v, to_stage: 'passed' })),
    ...replyActions(F, 'fundraising'),
    write: ({ id: pid }) => draftMessage(F, PURPOSES, { person_id: pid, target_id: Number(id) }, 'fundraising'),
    linkedin: async ({ id: pid }) => {
      await api.post(`${F}/linkedin`, { person_id: pid, target_id: Number(id) });
      toast('Task added. Send it by hand from your own account.');
    },
    reply: ({ id: pid }) => ask('Log a reply', replyFields('target_id', []).filter((f) => f.name !== 'target_id'),
      (v) => change('post', `/people/${pid}/replies`, { ...v, target_id: Number(id) })),
    addIntro: () => form('Add introduction', [
      { name: 'connector_name', label: 'Who could introduce us', required: true }, { name: 'connector_email', label: 'Their email', type: 'email' },
      { name: 'relationship_note', label: 'How they know the investor' }, { name: 'strength', label: 'How well, 0 to 100', type: 'number', whole: true },
    ], 'post', `${url}/introductions`),
    askIntro: async ({ id: iid }) => change('post', `/introductions/${iid}/ask`, undefined, 'Task added with a suggested text. Ask them yourself.'),
    intro: ({ id: iid }) => ask('Their answer', [
      { name: 'made', label: 'Did they introduce us?', required: true, options: [['yes', 'Yes'], ['no', 'No']] }, { name: 'note', label: 'Note', required: true },
    ], (v) => change('post', `/introductions/${iid}/answer`, { note: v.note, introduced: v.made === 'yes' })),
    meeting: () => ask('Schedule meeting', [
      { name: 'title', label: 'Title', required: true, value: `Meeting with ${name}` },
      { name: 'starts_at', label: 'Starts', type: 'datetime-local', required: true }, { name: 'ends_at', label: 'Ends', type: 'datetime-local', required: true },
      { name: 'location', label: 'Place or link' },
    ], (v) => change('post', `${url}/meetings`, { ...v, starts_at: utc(v.starts_at), ends_at: utc(v.ends_at) })),
    outcome: ({ id: mid }) => ask('Outcome', [
      { name: 'held', label: 'Did it take place?', required: true, options: [['yes', 'Yes'], ['no', 'No']] },
      { name: 'outcome', label: 'What was said', type: 'textarea', required: true },
      { name: 'next_step', label: 'Next step, added as your task' }, { name: 'next_step_on', label: 'By', type: 'date' },
    ], (v) => change('post', `/meetings/${mid}/outcome`, { ...v, held: v.held === 'yes' })),
    diligence: () => ask('What they asked for', [
      { name: 'item', label: 'Document or answer', required: true },
      { name: 'category', label: 'Area', required: true, value: 'general', options: ['general', 'legal', 'financial', 'technical', 'commercial', 'team', 'intellectual_property'] },
      { name: 'description', label: 'Details', type: 'textarea' }, { name: 'due_at', label: 'Due', type: 'date' },
    ], (v) => change('post', `${url}/diligence`, { ...v, ...(v.due_at ? { due_at: utc(v.due_at) } : {}) })),
    provide: ({ id: did }) => form('Provided', [{ name: 'where', label: 'What was given, and where it is', required: true }], 'post', `/diligence/${did}/provided`),
    note: () => form('Add to the timeline', [
      { name: 'kind', label: 'Type', required: true, options: ['note', 'call'] }, { name: 'summary', label: 'What happened', type: 'textarea', required: true },
    ], 'post', `${url}/notes`),
  });
}

/* -- messages and the data room -------------------------------------------------------------- */

async function renderMessages(host, nav) {
  const { items } = await api.get(`${F}/messages`, { limit: 200 });
  const messages = messageList(items, F, mayApprove('fundraising'), 'No messages. Open an investor in a round and choose Write beside a person.');
  show(host, html`${nav}${messages.markup}`, messages.actions);
}

async function renderDataRoom(host, nav) {
  const [{ items: files }, { items: links }] = await Promise.all([api.get(`${F}/files`), api.get(`${F}/links`)]);
  const writer = can('fundraising.write');
  const approver = mayApprove('fundraising');
  const shareable = files.filter((f) => f.access === 'investors' && !f.withdrawn_at);
  show(host, html`${nav}
    <p class="muted">A file is internal until an approver clears it. Each link is for one named person, needs its own approval,
      runs out by itself, and records every visit.</p>
    ${panel('Files', table([
      ['File', (f) => html`${f.withdrawn_at ? html`<s>${f.title}</s>` : f.title}<div class="muted">${f.filename}, ${Math.max(1, Math.round(f.size / 1024))} KB</div>`],
      ['Area', (f) => f.category], ['May be shown to', (f) => html`${pill(f.withdrawn_at ? 'withdrawn' : f.access)}<div class="muted">${f.cleared_by && `cleared by ${f.cleared_by}`}</div>`],
      ['Added by', (f) => f.uploaded_by],
      ['', (f) => html`<div class="inline-actions">${button('get', 'Download', { id: f.id, name: f.filename })}
        ${approver && !f.withdrawn_at ? button('access', f.access === 'internal' ? 'Clear for investors' : 'Make internal', { id: f.id, access: f.access === 'internal' ? 'investors' : 'internal' }) : ''}
        ${writer && !f.withdrawn_at ? button('withdraw', 'Withdraw', { id: f.id }) : ''}</div>`],
    ], files, 'No files yet.'), writer ? button('upload', 'Add file', {}, 'primary') : '')}
    ${panel('Links', table([
      ['For', (l) => html`${l.recipient}<div class="muted">${l.firm}</div>`], ['Files', (l) => l.files.map((f) => f.title).join(', ')],
      ['State', (l) => html`${pill(l.revoked_at ? 'withdrawn' : l.is_open ? 'active' : l.issued_at ? 'expired' : 'pending approval')}<div class="muted">${l.expires_at && `until ${day(l.expires_at)}`}</div>`],
      ['Opened', (l) => (l.views.length ? html`<details><summary>${l.views.length} times</summary>${l.views.map((v) => html`<div class="muted">${dateTime(v.at)}: ${v.file ?? 'the list'}</div>`)}</details>` : 'never')],
      ['', (l) => writer && html`<div class="inline-actions">${l.issued_at ? '' : button('issue', 'Create link', { id: l.id }, 'small primary')}
        ${l.is_open ? button('revoke', 'Stop link', { id: l.id }) : ''}</div>`],
    ], links, 'Nothing has been shared.'), writer && shareable.length ? button('share', 'Share files', {}, 'primary') : '')}`, {
    get: ({ id, name }) => download(`${F}/files/${id}/content`, name),
    upload: () => ask('Add file', [
      { name: 'file', label: 'File, up to 15 MB', type: 'file', required: true }, { name: 'title', label: 'Title', required: true },
      { name: 'category', label: 'Area', required: true, options: ['Business', 'Financial', 'Legal', 'Product', 'Team', 'Market'] },
    ], async ({ file, ...v }) => {
      await api.upload(`${F}/files`, file, { ...v, filename: file.name });
      reload();
    }, 'Add'),
    access: ({ id, access }) => change('post', `/files/${id}/access`, { access }),
    withdraw: ({ id }) => form('Withdraw this file', [{ name: 'reason', label: 'Reason', required: true }], 'post', `/files/${id}/withdraw`),
    share: async () => {
      const { items: rounds } = await api.get(`${F}/rounds`);
      const targets = (await Promise.all(rounds.filter((r) => r.status !== 'closed').map(async (r) => (
        await api.get(`${F}/rounds/${r.id}/targets`)).items.map((t) => [t.id, `${t.name}, ${r.name}`])))).flat();
      ask('Share files', [
        { name: 'target_id', label: 'Investor', required: true, whole: true, options: targets },
        { name: 'recipient', label: 'Person the link is for', required: true },
        { name: 'valid_days', label: 'Days it works for', type: 'number', whole: true, required: true, value: 14 },
        { name: 'file_ids', label: 'Files', type: 'checks', options: shareable.map((f) => [f.id, f.title]) },
      ], (v) => change('post', '/links', v, 'Sent for approval'), 'Request approval');
    },
    issue: async ({ id }) => {
      const { url } = await api.post(`${F}/links/${id}/issue`);
      const address = url.startsWith('http') ? url : `${window.location.origin}${url}`;
      ask('The link', [{ name: 'url', label: 'Copy it now. It is not shown again.', value: address }], async () => reload(), 'Done');
      reload();
    },
    revoke: ({ id }) => change('post', `/links/${id}/revoke`),
  });
}
