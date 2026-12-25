/* Fundraising: rounds, investors, messages and the data room. */

import {
  aiMissing, aiUse, autopilot, checklist, followWork, progress, searchFields, sectionActions, sections, siteFields, sitesOf, stepBar, stopWork,
} from '../ai.js';
import { api, dateTime, money } from '../api.js';
import { state as app, toast } from '../app.js';
import {
  basisFields, clearable, EMAIL_HINT, importCsv, mayApprove, draftMessage, messageList, replyActions, replyFields, sourceFields, timeline,
} from '../outreach.js';
import { addMeeting } from './meetings.js';
import {
  ask, button, can, download, facts, html, panel, people, pill, raw, reload, show, sourceLink, subtabs, table, words,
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

/* -- AI for a round: searching, and writing to the best ------------------------------ */

const LETTER = { topic: 'AI-enabled drones for industrial painting', ask: 'whether a short introductory call makes sense' };
const letterFields = (b = {}) => [
  { name: 'topic', label: 'What are the emails about?', required: true, value: b.topic ?? LETTER.topic },
  { name: 'ask', label: 'What do you want to ask them?', required: true, value: b.ask ?? LETTER.ask },
  { name: 'sender_name', label: 'Signed by', required: true, value: b.sender_name ?? app.me.full_name ?? app.me.name },
];

const investorFields = (state, brief) => [
  ...searchFields(brief ?? state.brief, state.most, 'What kind of investor?'),
  { name: 'kinds', label: 'Kinds, or none for all', type: 'checks', text: true, value: (brief ?? state.brief).kinds, options: Object.entries(state.kinds) },
];
const prepareFields = (brief) => [
  { name: 'prepare', label: 'Also prepare emails to the good ones that publish an address', type: 'checkbox', value: brief ? Boolean(brief.prepare) : true,
    hint: 'A campaign draft. You choose the addresses, read every email and approve before anything goes out.' },
  ...letterFields(brief),
];
const investorBrief = (v) => ({
  who: v.who, places: v.places, how_many: v.how_many, kinds: v.kinds, websites: sitesOf(v.websites), search: v.search ?? true,
  prepare: v.prepare ? { topic: v.topic, ask: v.ask, sender_name: v.sender_name } : null,
});

const findInvestors = (roundId, state) => () => ask('Find investors with AI', [...investorFields(state), ...siteFields, ...prepareFields()], async (v) => {
  await api.post(`${F}/rounds/${roundId}/find`, investorBrief(v));
  reload();
}, 'Find them');

/** A campaign draft for the chosen investors, then its own page. */
const writeTo = (roundId, ids) => ask(ids.length === 1 ? 'Write to this investor' : `Write to these ${ids.length} investors`, [
  ...letterFields(),
  { name: 'messages', label: 'Emails to each, if nobody answers', required: true, value: 3, whole: true, options: [[1, 'One'], [2, 'Two'], [3, 'Three']] },
], async (v) => {
  const made = await api.post(`${F}/rounds/${roundId}/campaign`, { ...v, target_ids: ids });
  if (made.left_out.length) toast(`Left out: ${made.left_out.join('; ')}`, 'bad');
  window.location.hash = `#/campaigns/${made.id}`;
}, 'Choose addresses');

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
  const guide = items.length ? '' : panel('Raise money with AI', html`<ol class="steps">
      <li><b>Describe your round.</b> How much, what for, and which sectors.</li>
      <li><b>AI finds investors.</b> It searches the web, reads each firm's own website and says why it fits or not.</li>
      <li><b>Write to the best.</b> AI writes each email from what their website says. You approve every one.</li>
      <li><b>Follow up.</b> Replies, meetings, due diligence and commitments are kept with the round.</li></ol>
      ${can('fundraising.write') ? button('add', 'Add your round', {}, 'primary') : ''}`);
  show(host, html`${nav}${guide}${panel('Rounds', table([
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
  const [auto, r, p, targets, commitments] = await Promise.all([
    api.get(`${F}/rounds/${id}/autopilot`), api.get(`${F}/rounds/${id}`), api.get(`${F}/rounds/${id}/progress`),
    api.get(`${F}/rounds/${id}/targets`), api.get(`${F}/rounds/${id}/commitments`),
  ]);
  const writer = can('fundraising.write');
  const cash = (v) => v && money(v, r.currency);
  const names = targets.items.map((t) => [t.id, t.name]);
  const a = p.analytics;
  const works = auto.work?.is_working || auto.pitch_work?.is_working;
  const running = auto.pitch_work?.is_working ? auto.pitch_work : auto.work;
  const pitch = r.pitch?.sections ?? [];
  const plan = autopilot(auto.plan, {
    url: `${F}/rounds/${id}/plan`, what: 'prepare emails to the best ones', last: auto.history,
    fields: (brief) => [...investorFields(auto, brief), ...prepareFields(brief)], toBrief: investorBrief,
  });
  const open = writer && r.status !== 'closed';
  const writePitch = async (body) => {
    await api.post(`${F}/rounds/${id}/pitch`, body);
    reload();
  };
  show(host, html`${nav}
    ${r.status === 'closed' ? '' : stepBar(['Describe the round', 'Find investors', 'Choose the best', 'Write to them', 'Meet and close'], roundStep(auto))}
    ${aiMissing(auto.ai)}
    ${auto.pitch_work?.is_working ? '' : progress(auto.work, 'AI is researching investors', writer)}
    ${progress(auto.pitch_work, 'AI is writing the summary', writer)}
    ${open ? nextStep(auto, works) : ''}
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
    ${open ? plan.markup : ''}
    ${panel('Investors in this round', table([
      ['Investor', (t) => link('targets', t.id, t.name)], ['Stage', (t) => pill(t.stage)],
      ['Fit', (t) => t.fit_score !== null && String(t.fit_score), 'num'], ['AI says', (t) => pill(t.analysis?.verdict)],
      ['Asked for', (t) => t.amount_requested && cash(t.amount_requested), 'num'], ['Next step', (t) => day(t.next_action_at)], ['Note', (t) => t.owner_note],
    ], targets.items, 'None yet. Let AI find them, import a list, or add one you know.'), writer ? html`<div class="inline-actions">
      ${targets.items.length ? html`<a class="btn" href="#/fundraising/investors">Compare them</a>` : ''}${auto.ai.ready ? '' : button('find', 'Search without AI')}${button('import', 'Import CSV')}${button('rank', 'Score all')}
      ${button('addTarget', 'Add investor')}</div>` : '')}
    ${panel('Summary for investors', html`<p class="hint">Written only from the company profile, verified statements and this round. What nobody has recorded
        is marked as a question. The valuation is never mentioned.</p>
      ${pitch.length ? html`${auto.pitch_is_checked ? '' : html`<p class="hint">Changed since the last check. Press Check again to have the whole text checked.</p>`}
        ${sections(pitch, r.pitch.findings, writer && !works, auto.ai.ready)}` : html`<p class="empty">Not written yet.</p>`}`,
    html`<div class="inline-actions">${pitch.length ? button('pitchPdf', 'PDF') : ''}
      ${writer && auto.ai.ready && !works ? html`${pitch.length ? button('pitchAgain', 'Write AI parts afresh') : ''}
        ${button('pitch', pitch.length ? 'Check again' : 'Write with AI', {}, pitch.length ? 'small' : 'primary')}` : ''}</div>`)}
    ${panel('How far they got', table([
      ['Reached', (s) => words(s.stage)], ['Investors', (s) => String(s.reached), 'num'],
    ], funnel(a.funnel).filter((x) => x.reached), 'No investor yet.'))}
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
    ...plan.actions,
    stop: running ? stopWork(running) : undefined,
    findAi: findInvestors(id, auto),
    readAi: () => change('post', `/rounds/${id}/read`, {}),
    pitch: () => writePitch({}),
    pitchAgain: () => writePitch({ again: true }),
    pitchPdf: () => download(`${F}/rounds/${id}/pitch.pdf`, `${r.name} summary.pdf`),
    ...sectionActions(pitch, (key, text) => change('put', `/rounds/${id}/pitch/${key}`, { text }), writePitch),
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
  if (works) followWork(host, running);
}

const lacks = (auto, ...keys) => auto.ready.some((x) => keys.includes(x.key) && !x.done);

function roundStep(auto) {
  const c = auto.counts;
  if (c.sending) return 4;
  if (c.campaigns) return 3;
  if (c.found) return 2;
  return lacks(auto, 'amount', 'sectors', 'thesis') ? 0 : 1;
}

/** One thing to do now, and why. */
function nextStep(auto, works) {
  const c = auto.counts;
  const draft = auto.campaigns.find((x) => ['draft', 'pending_approval'].includes(x.state));
  const at = roundStep(auto);
  const find = auto.ai.ready && !works;
  const [title, text, action] = [
    ['Describe the round', 'Fill in the amount, the sectors and why now. AI compares investors with exactly this.', button('edit', 'Fill it in', {}, 'primary')],
    ['Find investors', 'AI searches the web, reads each firm\'s own website, scores it against this round and says why it fits or not.', find ? button('findAi', 'Find investors with AI', {}, 'primary') : ''],
    ['Choose the best', html`${c.found} investors found, ${c.good} fit well. Compare them and choose who to write to.`, html`<a class="btn primary" href="#/fundraising/investors">Choose investors</a>`],
    ['Write to them', draft ? 'A campaign draft is waiting: choose the addresses, read the emails, approve.' : 'Your campaign is ready to continue.',
      html`<a class="btn primary" href="#/campaigns/${String((draft ?? auto.campaigns[0])?.id)}">Open the campaign</a>`],
    ['Meet and close', 'Emails are going out. Watch the replies, prepare meetings and record commitments below.', html`<a class="btn primary" href="#/fundraising/messages">See replies</a>`],
  ][at];
  return panel(`Next: ${title}`, html`<p>${text}</p>
    <div class="inline-actions">${action}
      ${at > 1 && find ? button('findAi', 'Find more with AI') : ''}
      ${c.found > c.read && find ? button('readAi', `Read ${c.found - c.read} not yet read`) : ''}</div>
    ${checklist(auto.ready, 'Ready to raise')}${aiUse(auto.ai)}`);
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

const FILTERS = [
  ['all', 'All', () => true], ['good', 'Good fit', (c) => ['strong', 'moderate'].includes(c.target?.analysis?.verdict)],
  ['mail', 'Can be emailed', (c) => canWrite(c)], ['open', 'Not written to', (c) => c.target && !c.campaign],
  ['unread', 'Not read yet', (c) => !c.target?.analysis], ['outside', 'Not in this round', (c) => !c.target],
];
// Somebody in a campaign that is not over gets no second one.
const canWrite = (c) => Boolean(c.target && !c.target.is_terminal && (!c.campaign || ['finished', 'cancelled'].includes(c.campaign.state)) && (c.best_address || c.addresses.length || c.people));
// What the person was looking at, kept while the page is drawn again.
const view = { round: null, filter: 'all', text: '', ticked: new Set() };

async function renderFirms(host, nav) {
  const { items: rounds } = await api.get(`${F}/rounds`);
  const open = rounds.filter((r) => r.status !== 'closed');
  const round = rounds.find((r) => r.id === view.round) ?? open[0] ?? rounds[0];
  const [{ items, kinds }, auto] = await Promise.all([
    api.get(`${F}/investor-cards`, round ? { round_id: round.id } : {}), round ? api.get(`${F}/rounds/${round.id}/autopilot`) : null]);
  const writer = can('fundraising.write');
  const busy = auto?.work?.is_working;
  const ready = writer && auto?.ai.ready && !busy && round.status !== 'closed';
  const [filter] = [FILTERS.find(([k]) => k === view.filter) ?? FILTERS[0]];
  const wanted = view.text.toLowerCase();
  const shown = items.filter(filter[2]).filter((c) => !wanted || JSON.stringify([c.name, c.kind, c.facts]).toLowerCase().includes(wanted));
  view.ticked = new Set([...view.ticked].filter((t) => items.some((c) => c.target?.id === t && canWrite(c))));
  const draw = () => renderFirms(host, nav);
  show(host, html`${nav}
    ${auto ? html`${aiMissing(auto.ai)}${progress(auto.work, 'AI is researching investors', writer)}` : ''}
    ${panel(html`Investors${round ? html` for ${round.name}` : ''}`, html`
      ${round ? '' : html`<p>Add a fundraising round first. AI compares every investor with it. <a href="#/fundraising">Add a round</a></p>`}
      ${rounds.length > 1 ? html`<div class="chips">${rounds.map((r) => button('round', r.name, { id: r.id }, r.id === round.id ? 'chip on' : 'chip'))}</div>` : ''}
      <div class="chips">${FILTERS.map(([k, label, test]) => button('filter', `${label} (${items.filter(test).length})`, { k }, k === filter[0] ? 'chip on' : 'chip'))}</div>
      <form class="find" role="search"><input name="text" type="search" aria-label="Search investors" placeholder="Name, sector or company they backed" value="${view.text}"></form>
      ${ready ? html`<div class="inline-actions pickbar"><span data-count></span>${button('write', 'Write to the ticked', {}, 'primary')}
        ${button('best', 'Tick the good ones')}${button('readTicked', 'Read the ticked again')}</div>` : ''}`,
    writer ? html`<div class="inline-actions">${ready ? button('findAi', 'Find with AI', {}, items.length ? 'small' : 'primary') : ''}
      ${button('import', 'Import CSV')}${button('add', 'Add investor')}</div>` : '')}
    ${shown.length ? html`<div class="cards">${shown.map((c) => investorCard(c, kinds, round, writer))}</div>`
    : html`<p class="empty">${items.length ? 'None fits this filter.' : 'No investors yet. Let AI find them, import a list, or add one you know.'}</p>`}
    <p class="hint">AI finds what a web search shows, not every investor there is. Facts come from each firm's own website and carry their source. The score is
      arithmetic from those facts; "AI says" is an opinion. An import needs a "firm" column. It can also have person, title, email, website, type, headquarters,
      sectors, stages, geographies, cheque_min, cheque_max, thesis, portfolio, linkedin, source_url and evidence.</p>`, {
    round: ({ id }) => { view.round = id; view.ticked.clear(); return draw(); },
    filter: ({ k }) => { view.filter = k; return draw(); },
    findAi: round && auto ? findInvestors(round.id, auto) : undefined,
    stop: busy ? stopWork(auto.work) : undefined,
    best: () => {
      const good = items.filter((c) => canWrite(c) && FILTERS[1][2](c));
      if (!good.length) throw new Error('No good fit with an address that has not been written to');
      good.forEach((c) => view.ticked.add(c.target.id));
      return draw();
    },
    write: () => {
      if (!view.ticked.size) throw new Error('Tick at least one investor');
      writeTo(round.id, [...view.ticked]);
    },
    readTicked: () => {
      if (!view.ticked.size) throw new Error('Tick at least one investor');
      return change('post', `/rounds/${round.id}/read`, { target_ids: [...view.ticked].slice(0, 25) });
    },
    addTo: ({ id }) => change('post', `/rounds/${round.id}/targets`, { firm_id: id }),
    import: () => importInvestors(round && round.status !== 'closed' ? { round_id: round.id } : {}),
    add: () => ask('Add investor', [...firmFields(), { name: 'allow_similar', label: 'Add even if a similar name exists', type: 'checkbox' }], async (v) => {
      const made = await api.post(`${F}/investors`, v);
      window.location.hash = `#/fundraising/investors/${made.id}`;
    }),
  });
  const count = () => {
    const box = host.querySelector('[data-count]');
    if (box) box.textContent = `${view.ticked.size} ticked`;
  };
  count();
  for (const box of host.querySelectorAll('[name=pick]')) {
    box.addEventListener('change', () => {
      view.ticked[box.checked ? 'add' : 'delete'](Number(box.value));
      count();
    });
  }
  host.querySelector('form.find').addEventListener('submit', (event) => {
    event.preventDefault();
    view.text = event.target.elements.text.value.trim();
    draw();
  });
  if (busy) followWork(host, auto.work);
}

/** AI's opinion with the recorded words it rests on. */
const opinion = (a) => html`${a.why.map((w) => html`<p>${w.text}</p><blockquote>${w.fact}</blockquote>`)}
  ${a.concerns.length ? html`<h4>Speaks against it</h4><ul>${a.concerns.map((x) => html`<li>${x}</li>`)}</ul>` : ''}
  ${a.angle ? html`<h4>How to open</h4><p>${a.angle}</p>` : ''}
  ${a.questions.length ? html`<h4>They will probably ask</h4><ul>${a.questions.map((x) => html`<li>${x}</li>`)}</ul>` : ''}`;

function investorCard(c, kinds, round, writer) {
  const t = c.target;
  const a = t?.analysis;
  // The most telling sentence: for a poor match, what speaks against it.
  const good = FILTERS[1][2](c);
  const lead = good ? a?.why[0]?.text ?? a?.concerns[0] : a?.concerns[0] ?? a?.why[0]?.text;
  const known = (name) => (c.facts[name] ? factText(c.facts[name]) : '');
  const size = c.cheque ? c.cheque.quote : [known('cheque_min'), known('cheque_max')].filter(Boolean).map((v) => money(v, round?.currency ?? 'INR')).join(' to ');
  return html`<article class="tile"><div class="panel-head"><h3>
      ${writer && canWrite(c) ? html`<input type="checkbox" name="pick" value="${String(t.id)}" aria-label="Choose ${c.name}" ${raw(view.ticked.has(t.id) ? 'checked' : '')}>` : ''}
      ${t ? link('targets', t.id, c.name) : link('investors', c.firm_id, c.name)}</h3>
      <div>${a ? pill(a.verdict) : pill(c.researched_at ? 'no opinion' : 'not read')}</div></div>
    <p class="muted">${[kinds[c.kind] ?? words(c.kind), known('geographies')].filter(Boolean).join(' · ')}
      ${t && t.fit_score !== null ? html` · <b>${String(Math.round(t.fit_score))}</b> of 100` : ''} ${t ? pill(t.stage) : ''}</p>
    ${facts([['Sectors', known('sectors')], ['Stages', known('stages')], ['Invests', size], ['Related companies', known('related_portfolio')],
      ['Email', c.best_address ?? (c.addresses.length ? `${c.addresses.length} personal addresses` : c.people ? `${c.people} people recorded` : 'none published')]])}
    ${c.research_note ? html`<p class="error">${c.research_note}</p>` : ''}
    ${lead ? html`<p>${lead}</p>` : ''}
    <details><summary>Why, and where it says so</summary>${a ? opinion(a) : ''}
      ${Object.entries(c.facts).filter(([, f]) => f.quote).map(([name, f]) => html`<h4>${Object.fromEntries(FACTS)[name] ?? words(name)} ${f.verified ? pill('verified') : ''}</h4>
        <blockquote>${f.quote} ${sourceLink(f)}</blockquote>`)}
      ${c.team.length ? html`<h4>Who invests</h4><ul>${c.team.map((p) => html`<li>${p.name}, ${p.title} ${sourceLink({ source_url: p.url })}</li>`)}</ul>` : ''}</details>
    <div class="inline-actions">${c.campaign ? html`<a class="btn" href="#/campaigns/${String(c.campaign.id)}">In campaign: ${words(c.campaign.state)}</a>` : ''}
      ${!t && writer && round && round.status !== 'closed' ? button('addTo', 'Add to this round', { id: c.firm_id }) : ''}
      ${/^https?:\/\//.test(c.website ?? '') ? html`<a class="btn" href="${c.website}" target="_blank" rel="noopener noreferrer">Website</a>` : ''}</div></article>`;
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
    ${t.analysis ? panel(html`What AI thinks ${pill(t.analysis.verdict)}`, html`${opinion(t.analysis)}<p class="hint">An opinion from the recorded facts, ${day(t.analysis.at)}. It does not change the score.</p>`) : ''}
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
      ['When', (m) => `${dateTime(m.starts_at)} UTC`], ['Meeting', (m) => html`<a href="#/meetings/${String(m.id)}">${m.title}</a><div class="muted">${m.location}</div>`],
      ['Outcome', (m) => m.outcome_note && html`<div class="pre">${m.outcome_note}</div>`],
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
    meeting: () => addMeeting({ target_id: Number(id) }, `Meeting with ${name}`),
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
  const [{ items }, o, { items: rounds }] = await Promise.all([api.get(`${F}/messages`, { limit: 200 }), api.get(`${F}/outreach`), api.get(`${F}/rounds`)]);
  const messages = messageList(items, F, mayApprove('fundraising'), 'No messages. Open an investor in a round and choose Write beside a person.');
  const writer = can('fundraising.write');
  const round = rounds.find((r) => r.status === 'active') ?? rounds.find((r) => r.status !== 'closed');
  const t = o.totals;
  const waiting = o.campaigns.filter((c) => ['draft', 'pending_approval'].includes(c.state));
  const at = t.replied ? 3 : t.reached ? 2 : waiting.length ? 1 : 0;
  const singles = items.filter((m) => !m.campaign_recipient_id && m.state === 'draft').length;
  show(host, html`${nav}
    ${stepBar(['Choose investors', 'Read and approve', 'Sending', 'Answer and meet'], at)}
    ${panel('What to do now', html`<ul class="todo">
        ${waiting.map((c) => html`<li><a href="#/campaigns/${String(c.id)}">${c.name}</a>: ${c.state === 'draft' ? (c.people ? 'read the emails and approve them' : 'choose the addresses to write to') : 'waits for approval in the Inbox'}</li>`)}
        ${singles ? html`<li>${singles} single ${singles === 1 ? 'message waits' : 'messages wait'} below for approval</li>` : ''}
        ${o.gmail ? '' : html`<li>Connect Gmail, or nothing can be sent. <a href="#/settings">Settings</a></li>`}
        ${waiting.length || singles ? '' : html`<li>${round ? html`Choose who to write to. AI writes each email from what their website says.` : html`<a href="#/fundraising">Add a round</a> first.`}</li>`}</ul>`,
    writer && round ? html`<a class="btn primary" href="#/fundraising/investors">Choose investors</a>` : '')}
    <div class="grid cols-3">${[
      ['Investors in campaigns', t.people, `${o.campaigns.length} campaigns`], ['Written to', t.reached, 'at least one email went out'],
      ['Answered', t.replied, `${t.interested} interested`], ['Met', t.met, 'reached a meeting'],
    ].map(([label, value, sub]) => html`<div class="metric"><div class="label">${label}</div><div class="value">${String(value)}</div><div class="sub">${sub}</div></div>`)}</div>
    <div class="spaced"></div>
    ${panel('Replies', o.replies.length ? html`<ul class="plain">${o.replies.map((x) => html`<li><span class="muted">${dateTime(x.occurred_at)}</span>
        ${x.target_id ? link('targets', x.target_id, x.firm ?? x.person) : x.firm ?? x.person} ${pill(x.reply_class)}<div class="pre">${x.summary}</div></li>`)}</ul>`
      : html`<p class="empty">No answers yet. Replies in Gmail are read by themselves and appear here.</p>`)}
    ${panel('Coming meetings', table([['When', (m) => `${dateTime(m.starts_at)} UTC`], ['Meeting', (m) => html`<a href="#/meetings/${String(m.id)}">${m.title}</a>`], ['With', (m) => m.firm]], o.meetings, 'None planned.'))}
    ${panel('Campaigns to investors', table([
      ['Campaign', (c) => html`<a href="#/campaigns/${String(c.id)}">${c.name}</a>`], ['State', (c) => pill(c.state)], ['People', (c) => String(c.people), 'num'],
      ['Written to', (c) => String(c.results.reached), 'num'], ['Replied', (c) => String(c.results.replied), 'num'], ['Interested', (c) => String(c.results.interested), 'num'],
    ], o.campaigns, 'None yet.'), html`<a class="btn" href="#/campaigns/sending_mode">How sending works</a>`)}
    <h2>Single messages</h2>${messages.markup}`, messages.actions);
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
