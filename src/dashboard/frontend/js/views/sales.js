/* Sales: accounts, leads, opportunities, documents, orders, messages, tenders. */

import { api, date, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import {
  basisFields, clearable, EMAIL_HINT, importCsv, mayApprove, draftMessage, messageList, replyActions, replyFields, sourceFields, timeline,
} from '../outreach.js';
import { addMeeting } from './meetings.js';
import {
  ask, button, can, download, facts, html, panel, people, pill, reload, show, sourceLink, subtabs, table, words,
} from '../ui.js';

const TABS = ['leads', 'accounts', 'opportunities', 'orders', 'messages', 'tenders', 'products', 'capabilities', 'segments'];
const S = '/api/sales';

export async function renderSales(host, [tab = 'leads', id] = []) {
  const nav = html`<h1>Sales</h1>${subtabs('sales', TABS, tab)}`;
  const screens = {
    leads: id ? renderLead : renderLeads,
    accounts: id ? renderAccount : renderAccounts,
    opportunities: id ? renderOpportunity : renderOpportunities,
    orders: renderOrders,
    messages: renderMessages,
    tenders: renderTenders,
    products: renderProducts,
    capabilities: renderCapabilities,
    segments: renderSegments,
  };
  await (screens[tab] ?? renderLeads)(host, nav, id);
}

/** Send something, say so, and show the result. */
async function change(method, path, body, done) {
  const result = await api[method](`${S}${path}`, body);
  if (done) toast(done);
  reload();
  return result;
}

const form = (title, fields, method, path, label) =>
  ask(title, fields, (v) => change(method, path, v), label);

const link = (kind, id, text) => html`<a href="#/sales/${kind}/${String(id)}">${text}</a>`;

/* -- accounts -------------------------------------------------------------- */

const accountFields = (v = {}) => [
  { name: 'name', label: 'Company name', required: true, value: v.name },
  { name: 'domain', label: 'Website', value: v.domain },
  { name: 'kind', label: 'Type', required: true, value: v.kind ?? 'prospect', options: ['prospect', 'customer', 'distributor', 'integrator', 'partner', 'public_buyer'] },
  { name: 'industry', label: 'Industry', value: v.industry },
  { name: 'country', label: 'Country', value: v.country },
  { name: 'city', label: 'City', value: v.city },
  { name: 'gstin', label: 'GSTIN', value: v.gstin },
  { name: 'notes', label: 'Notes', type: 'textarea', value: v.notes },
  ...sourceFields(v),
];

async function renderAccounts(host, nav) {
  const { items, total } = await api.get(`${S}/accounts`, { limit: 500 });
  show(host, html`${nav}${panel(`Accounts (${total})`, table([
    ['Name', (a) => link('accounts', a.id, a.name)],
    ['Type', (a) => words(a.kind)],
    ['Industry', (a) => a.industry],
    ['City', (a) => a.city],
    ['Confidence', (a) => pill(a.confidence)],
    ['', sourceLink],
  ], items, 'No accounts yet. Add one, import a list, or search a segment.'),
  html`<div class="inline-actions">${button('import', 'Import CSV')}${button('add', 'Add account', {}, 'primary')}</div>`)}`, {
    add: () => ask('Add account', [
      ...accountFields(),
      { name: 'allow_similar', label: 'Add even if a similar name exists', type: 'checkbox' },
    ], async (v) => {
      const account = await api.post(`${S}/accounts`, v);
      window.location.hash = `#/sales/accounts/${account.id}`;
    }),
    import: () => importAccounts(),
  });
}

const importAccounts = () => importCsv(`${S}/imports/accounts`, {}, (r) => `${r.created} accounts added`, async (done) => {
  reload();
  if (done.import_id && !window.confirm(`Added ${done.created} accounts. Keep them?`)) {
    const undone = await api.post(`${S}/imports/${done.import_id}/undo`);
    toast(`${undone.archived} accounts archived`);
    reload();
  }
});

const contactFields = (v = {}) => [
  { name: 'full_name', label: 'Name', required: true, value: v.full_name },
  { name: 'title', label: 'Job title', value: v.title },
  { name: 'buying_role', label: 'Part in the decision', required: true, value: v.buying_role ?? 'unknown', options: ['unknown', 'decision_maker', 'procurement', 'technical_evaluator', 'user', 'influencer', 'gatekeeper'] },
  { name: 'email', label: 'Email', type: 'email', value: v.email, hint: EMAIL_HINT },
  { name: 'phone', label: 'Phone', value: v.phone },
  { name: 'linkedin_url', label: 'LinkedIn page', type: 'url', value: v.linkedin_url },
  ...basisFields(v),
  ...sourceFields(v),
];

async function renderAccount(host, nav, id) {
  const a = await api.get(`${S}/accounts/${id}`);
  const leadOptions = a.leads.map((l) => [l.id, l.title]);
  const findings = a.findings.filter((f) => !f.is_dismissed);
  const toConfirm = a.contacts.filter((c) => c.email && c.lawful_basis === 'none');
  show(host, html`${nav}
    ${panel(a.name, html`${facts([
      ['Type', words(a.kind)], ['Website', a.domain], ['Industry', a.industry],
      ['Place', [a.city, a.country].filter(Boolean).join(', ')], ['GSTIN', a.gstin],
      ['Confidence', pill(a.confidence)], ['Last checked', a.last_verified_on], ['Source', sourceLink(a)],
      ['Evidence', a.evidence], ['Notes', a.notes],
    ])}`, button('edit', 'Edit'))}
    ${panel('People', table([
      ['Name', (c) => html`${c.full_name}<div class="muted">${c.title}</div>`],
      ['Role', (c) => words(c.buying_role)],
      ['Email', (c) => html`${c.email} ${c.email_invalid_at ? pill('bounced') : ''}`],
      ['Basis', (c) => words(c.lawful_basis)],
      ['', (c) => html`<div class="inline-actions">${button('contact', 'Edit', { id: c.id })}
        ${c.email && leadOptions.length ? button('write', 'Write', { id: c.id }) : ''}
        ${c.linkedin_url && leadOptions.length ? button('linkedin', 'LinkedIn task', { id: c.id }) : ''}
        ${button('reply', 'Log reply', { id: c.id })}</div>`],
    ], a.contacts), html`<div class="inline-actions">${toConfirm.length ? button('basis', 'Confirm basis for all') : ''}${button('contact', 'Add person')}</div>`)}
    ${panel('Published on their website', html`
      <p class="muted">${a.researched_at ? `Read ${dateTime(a.researched_at)}. ${a.research_note ?? ''}` : 'Not read yet.'}</p>
      ${findings.length ? table([
        ['Type', (f) => words(f.kind)],
        ['Found', (f) => (/^https?:/.test(f.value) ? html`<a href="${f.value}" target="_blank" rel="noopener noreferrer">${f.value}</a>` : f.value)],
        ['Where', (f) => html`<a href="${f.page_url}" target="_blank" rel="noopener noreferrer">page</a><div class="muted">${f.context}</div>`],
        ['', (f) => html`<div class="inline-actions">${f.kind === 'email' ? (f.contact_id ? pill('contact added') : button('useEmail', 'Make a contact', { id: f.id })) : ''}
          ${button('dismiss', 'Dismiss', { id: f.id })}</div>`],
      ], findings) : ''}`, a.domain && can('sales.write') ? button('research', 'Read their website') : '')}
    ${panel('Leads', table([
      ['Lead', (l) => link('leads', l.id, l.title)], ['Stage', (l) => pill(l.stage)], ['Score', (l) => l.score, 'num'],
    ], a.leads), button('lead', 'Add lead'))}
    ${panel('Opportunities and orders', html`${table([
      ['Opportunity', (o) => link('opportunities', o.id, o.name)], ['Stage', (o) => pill(o.stage)],
      ['Expected', (o) => o.expected_value && money(o.expected_value, o.currency), 'num'],
    ], a.opportunities)}${a.orders.length ? table([
      ['Purchase order', (o) => o.po_number], ['State', (o) => pill(o.state)], ['Amount', (o) => money(o.amount, o.currency), 'num'],
    ], a.orders) : ''}`)}
    ${panel('Timeline', timeline(a.activities, can('sales.write')), button('activity', 'Add note'))}`, {
    research: async () => {
      const r = await api.post(`${S}/accounts/${id}/research`);
      toast(r.problem ?? `${r.pages.length} pages read, ${r.new} new findings`, r.problem ? 'bad' : 'ok');
      reload();
    },
    useEmail: ({ id: fid }) => form('Make a contact', [
      { name: 'full_name', label: 'Name', hint: 'Leave empty for a shared mailbox such as purchase@. Never work a name out from the address.' },
      { name: 'title', label: 'Job title' },
    ], 'post', `/findings/${fid}/contact`),
    dismiss: ({ id: fid }) => change('post', `/findings/${fid}/dismiss`),
    basis: () => ask('Published for business enquiries', [
      { name: 'note', label: `Why these ${toConfirm.length} addresses may be written to`, type: 'textarea', required: true,
        hint: 'Applies only to addresses whose source page is on the organisation\'s own website.' },
    ], async (v) => {
      const r = await api.post(`${S}/contacts/confirm-basis`, { ...v, contact_ids: toConfirm.map((c) => c.id) });
      toast(`${r.confirmed} confirmed${r.refused.length ? `, ${r.refused.length} not on their own site` : ''}`, r.refused.length ? 'bad' : 'ok');
      reload();
    }),
    edit: () => form('Edit account', clearable(accountFields(a)), 'patch', `/accounts/${id}`),
    contact: ({ id: cid }) => {
      const c = a.contacts.find((x) => x.id === cid);
      form(c ? 'Edit person' : 'Add person', c ? clearable(contactFields(c)) : contactFields(),
        c ? 'patch' : 'post', c ? `/contacts/${cid}` : `/accounts/${id}/contacts`);
    },
    ...replyActions(S, 'sales'),
    write: ({ id: cid }) => draftMessage(S, ['introduction', 'meeting_request', 'site_visit', 'tender_enquiry', 'distributor', 'post_meeting', 'proposal_follow_up', 'follow_up', 'reactivation'],
      { contact_id: cid }, 'sales', [{ name: 'lead_id', label: 'About', options: leadOptions, required: true, whole: true }]),
    linkedin: ({ id: cid }) => ask('LinkedIn task', [
      { name: 'lead_id', label: 'About', options: leadOptions, required: true, whole: true },
    ], async (v) => {
      await api.post(`${S}/linkedin`, { ...v, contact_id: cid });
      toast('Task added. Send it by hand from your own account.');
    }, 'Add task'),
    reply: ({ id: cid }) => form('Log a reply', replyFields('lead_id', leadOptions), 'post', `/contacts/${cid}/replies`),
    lead: () => ask('Add lead', leadFields(), async (v) => {
      const lead = await api.post(`${S}/leads`, { ...v, account_id: Number(id) });
      window.location.hash = `#/sales/leads/${lead.id}`;
    }),
    activity: () => form('Add to the timeline', [
      { name: 'kind', label: 'Type', required: true, options: ['note', 'call', 'meeting', 'site_survey', 'linkedin'] },
      { name: 'summary', label: 'What happened', type: 'textarea', required: true },
    ], 'post', `/accounts/${id}/activities`),
  });
}

/* -- leads ------------------------------------------------------------------- */

const leadFields = (v = {}, owners = null) => [
  { name: 'title', label: 'Need', required: true, value: v.title },
  { name: 'use_case', label: 'Use case', type: 'textarea', value: v.use_case },
  { name: 'estimated_value', label: 'Our estimate of the deal', value: v.estimated_value, hint: 'A guess. Kept apart from the budget.' },
  { name: 'confirmed_budget', label: 'Budget the customer confirmed', value: v.confirmed_budget },
  { name: 'budget_evidence', label: 'Evidence for the budget', type: 'textarea', value: v.budget_evidence },
  { name: 'next_follow_up_on', label: 'Follow up on', type: 'date', value: v.next_follow_up_on },
  ...(owners ? [{ name: 'owner_id', label: 'Owner', options: owners, whole: true, value: v.owner_id }] : []),
  ...sourceFields(v),
];

async function renderLeads(host, nav) {
  const { items, total } = await api.get(`${S}/leads`, { limit: 500 });
  show(host, html`${nav}${panel(`Leads (${total})`, table([
    ['Lead', (l) => html`${link('leads', l.id, l.title)}<div class="muted">${l.account_name}</div>`],
    ['Stage', (l) => pill(l.stage)],
    ['Score', (l) => l.score, 'num'],
    ['Assessed', (l) => l.score_detail && `${l.score_detail.coverage}%`, 'num'],
    ['Estimate', (l) => l.estimated_value && money(l.estimated_value, l.currency), 'num'],
    ['Confirmed budget', (l) => l.confirmed_budget && money(l.confirmed_budget, l.currency), 'num'],
    ['Follow up', (l) => l.next_follow_up_on],
  ], items, 'No leads yet. Open an account to add one.'))}`);
}

const NEXT = { discovered: 'enriched', enriched: 'qualified', qualified: 'contacted', contacted: 'engaged', nurture: 'enriched', lost: 'enriched' };

async function renderLead(host, nav, id) {
  const [l, { weights }, owners] = await Promise.all([
    api.get(`${S}/leads/${id}`), api.get(`${S}/qualification`), people(),
  ]);
  const rated = Object.fromEntries(l.assessments.map((x) => [x.criterion, x]));
  const next = NEXT[l.stage];
  show(host, html`${nav}
    ${panel(l.title, html`<p>${link('accounts', l.account_id, l.account_name)} ${pill(l.stage)}</p>${facts([
      ['Use case', l.use_case], ['Owner', Object.fromEntries(owners)[l.owner_id]],
      ['Our estimate', l.estimated_value && money(l.estimated_value, l.currency)],
      ['Confirmed budget', l.confirmed_budget && money(l.confirmed_budget, l.currency)], ['Budget evidence', l.budget_evidence],
      ['Follow up', l.next_follow_up_on], ['Confidence', pill(l.confidence)], ['Source', sourceLink(l)], ['Evidence', l.evidence],
      ['Closed because', l.closed_reason],
    ])}`, html`<div class="inline-actions">${button('edit', 'Edit')}
      ${next ? button('move', `Mark ${next}`, { stage: next }, 'small primary') : ''}
      ${l.stage === 'engaged' ? button('convert', 'Convert to opportunity', {}, 'small primary') : ''}
      ${l.stage === 'converted' ? '' : html`${button('close', 'Nurture', { stage: 'nurture' })}${button('close', 'Lost', { stage: 'lost' })}`}</div>`)}
    ${can('sales.write') ? button('meeting', 'Add meeting') : ''}
    ${panel(`Qualification: ${l.score ?? 'no score'}${l.score_detail ? `, ${l.score_detail.coverage}% assessed` : ''}`, table([
      ['Criterion', ([c]) => words(c)],
      ['Weight', ([, w]) => String(w), 'num'],
      ['Rating (0 to 5)', ([c]) => rated[c] && String(rated[c].rating), 'num'],
      ['Based on', ([c]) => rated[c] && html`${rated[c].basis}<div class="muted">${rated[c].assessed_by}</div>`],
      ['', ([c]) => button('rate', rated[c] ? 'Change' : 'Rate', { criterion: c })],
    ], Object.entries(weights)))}`, {
    meeting: () => addMeeting({ lead_id: Number(id) }, `Meeting with ${l.account_name}`),
    edit: () => form('Edit lead', clearable(leadFields(l, owners)), 'patch', `/leads/${id}`),
    move: (v) => change('post', `/leads/${id}/stage`, v),
    close: ({ stage }) => ask(`Move to ${stage}`, [{ name: 'reason', label: 'Reason', required: true }],
      (v) => change('post', `/leads/${id}/stage`, { ...v, stage })),
    convert: async () => {
      const o = await api.post(`${S}/leads/${id}/convert`);
      window.location.hash = `#/sales/opportunities/${o.id}`;
    },
    rate: ({ criterion }) => ask(`Rate ${words(criterion)}`, [
      { name: 'rating', label: 'Rating', required: true, whole: true, options: [0, 1, 2, 3, 4, 5], value: rated[criterion]?.rating },
      { name: 'basis', label: 'Based on', type: 'textarea', required: true, value: rated[criterion]?.basis },
    ], (v) => change('post', `/leads/${id}/assessments`, { ...v, criterion })),
  });
}

/* -- opportunities and documents -------------------------------------------------- */

const STAGES = ['discovery_meeting', 'site_assessment', 'technical_evaluation', 'pilot_proposal', 'commercial_proposal', 'negotiation'];

async function renderOpportunities(host, nav) {
  const [{ items }, { stages }] = await Promise.all([
    api.get(`${S}/opportunities`, { limit: 500 }), api.get(`${S}/forecast`),
  ]);
  show(host, html`${nav}
    ${panel('Pipeline', table([
      ['Stage', (s) => words(s.stage)], ['Count', (s) => String(s.count), 'num'],
      ['Expected', (s) => money(s.expected_value, s.currency), 'num'],
      ['Weighted by probability', (s) => money(s.weighted_value, s.currency), 'num'],
      ['Without a value', (s) => String(s.without_value), 'num'],
    ], stages.sort((a, b) => STAGES.indexOf(a.stage) - STAGES.indexOf(b.stage)), 'No open opportunities.'))}
    ${panel('Opportunities', table([
      ['Name', (o) => html`${link('opportunities', o.id, o.name)}<div class="muted">${o.account_name}</div>`],
      ['Stage', (o) => pill(o.stage)], ['Expected', (o) => o.expected_value && money(o.expected_value, o.currency), 'num'],
      ['Probability', (o) => `${o.probability}%`, 'num'], ['Close', (o) => o.expected_close_on],
    ], items, 'None yet. Convert an engaged lead.'))}`);
}

const siteFields = (v = {}) => [
  ['site_name', 'Site', {}], ['address', 'Address', {}], ['planned_on', 'Visit planned for', { type: 'date' }], ['assessed_on', 'Visited on', { type: 'date' }],
  ['assessor', 'Assessed by', {}], ['structure', 'Structure, for example a silo or a bridge', {}], ['material', 'Material', {}],
  ['height_m', 'Height in metres', {}], ['area_sqm', 'Surface to paint, in square metres', {}], ['surface_condition', 'Condition of the surface', { type: 'textarea' }],
  ['existing_coating', 'Existing coating', {}], ['access_note', 'How it is reached', { type: 'textarea' }], ['utilities_note', 'Power and water', {}],
  ['obstacles', 'Obstacles', { type: 'textarea' }], ['hazards', 'Hazards, or that none were found', { type: 'textarea' }],
  ['airspace_note', 'Is flying allowed here, and under what rule?', { type: 'textarea' }],
  ['airspace_source', 'Where that was looked up, and when', { hint: 'For example the official airspace map. A person must check this for each site.' }],
  ['permissions_needed', 'Permissions still needed', { type: 'textarea' }], ['customer_rules', "The customer's own site rules", { type: 'textarea' }], ['notes', 'Notes', { type: 'textarea' }],
].map(([name, label, more]) => ({ name, label, value: v[name], required: name === 'site_name', ...more }));

async function renderOpportunity(host, nav, id) {
  const [o, { items: products }, owners] = await Promise.all([
    api.get(`${S}/opportunities/${id}`), api.get(`${S}/products`), people(),
  ]);
  const options = products.filter((p) => p.is_active && p.currency === o.currency).map((p) => [p.id, `${p.sku} ${p.name}`]);
  const writer = can('sales.write');
  const doc = (did) => o.documents.find((d) => d.id === did);
  const open = !['won', 'lost'].includes(o.stage);

  const docFields = (d = {}) => [
    ...(d.id ? [] : [{ name: 'kind', label: 'Type', required: true, options: ['quotation', 'product_proposal', 'technical_proposal', 'commercial_proposal', 'pilot_proposal', 'proof_of_concept', 'scope_of_work', 'statement_of_work', 'service_proposal', 'distributor_agreement'] }]),
    { name: 'title', label: 'Title', required: true, value: d.title ?? o.name },
    { name: 'scope', label: 'Scope', type: 'textarea', value: d.scope ?? o.requirements },
    { name: 'exclusions', label: 'Not included', type: 'textarea', value: d.exclusions },
    { name: 'payment_terms', label: 'Payment terms', type: 'textarea', value: d.payment_terms },
    { name: 'delivery_estimate', label: 'Delivery estimate', value: d.delivery_estimate, hint: 'Shown to the customer as an estimate, not a commitment.' },
    { name: 'valid_until', label: 'Prices valid until', type: 'date', value: d.valid_until },
  ];
  const kept = (d) => d.lines.map(({ product_id, quantity, unit_price, discount_percent, description }) => (
    { product_id, quantity, unit_price, discount_percent, description }));

  const docButtons = (d) => {
    const b = (action, label, cls) => button(action, label, { id: d.id }, cls);
    return html`<div class="inline-actions">
      ${['draft', 'pending_approval'].includes(d.state) ? html`${b('editDoc', 'Edit')}${b('line', 'Add line')}
        ${d.lines.length ? b('clear', 'Remove lines') : ''}` : ''}
      ${d.state === 'draft' ? b('requestIssue', 'Request approval', 'small primary') : ''}
      ${d.state === 'pending_approval' ? b('issue', 'Issue', 'small primary') : ''}
      ${d.state === 'issued' ? html`${b('answer', 'Customer answered')}${b('revise', 'New version')}` : ''}
      ${d.state === 'accepted' && open ? b('order', 'Record purchase order', 'small primary') : ''}
      ${b('pdf', 'PDF')}</div>`;
  };

  show(host, html`${nav}
    ${panel(o.name, html`<p>${link('accounts', o.account_id, o.account_name)} ${pill(o.stage)}</p>${facts([
      ['Expected value', o.expected_value && money(o.expected_value, o.currency)],
      ['Confirmed budget', o.confirmed_budget && money(o.confirmed_budget, o.currency)],
      ['Probability', `${o.probability}%`], ['Expected close', o.expected_close_on], ['Requirements', o.requirements],
      ['Technical feasibility', words(o.feasibility)], ['Feasibility note', o.feasibility_note], ['Site survey', o.site_survey],
      ['Pilot', o.pilot_requirements], ['Competitors', o.competitors], ['Closed because', o.closed_reason],
    ])}`, html`<div class="inline-actions">${button('edit', 'Edit')}${open ? button('stage', 'Move stage', {}, 'small primary') : ''}</div>`)}
    ${panel('What they need', table([
      ['Requirement', (r) => html`${r.description}<div class="muted">${words(r.category)}${r.is_essential ? ', essential' : ''} · ${r.source}</div>`],
      ['Can we?', (r) => html`${pill(r.can_meet)}<div class="muted">${r.basis}</div>`],
      ['', (r) => writer && button('requirement', 'Edit', { id: r.id })],
    ], o.requirement_records, 'Nothing recorded.'), writer ? button('requirement', 'Add requirement') : '')}
    ${panel('Site assessments', table([
      ['Site', (x) => html`${x.site_name}<div class="muted">${x.address}</div>`],
      ['Visit', (x) => x.assessed_on ?? (x.planned_on && `planned ${x.planned_on}`)],
      ['Structure', (x) => [x.structure, x.height_m && `${Number(x.height_m)} m high`, x.area_sqm && `${Number(x.area_sqm)} sq m`].filter(Boolean).join(', ')],
      ['Conclusion', (x) => html`${pill(x.outcome)}<div class="muted">${x.outcome_note}</div>`],
      ['', (x) => writer && !x.outcome && html`<div class="inline-actions">${button('site', 'Edit', { id: x.id })}${button('conclude', 'Conclude', { id: x.id })}</div>`],
    ], o.site_assessments, 'None.'), writer ? button('site', 'Add site') : '')}
    ${panel('Meetings', table([
      ['When', (m) => `${dateTime(m.starts_at)} UTC`], ['Meeting', (m) => html`<a href="#/meetings/${String(m.id)}">${m.title}</a>`], ['Outcome', (m) => m.outcome_note],
    ], o.meetings, 'None.'), writer ? button('meeting', 'Add meeting') : '')}
    ${o.documents.map((d) => panel(html`${d.number} ${pill(d.state)}`, html`
      <p>${d.title} <span class="muted">${words(d.kind)}${d.valid_until ? `, valid until ${d.valid_until}` : ''}</span></p>
      ${d.below_floor.length ? html`<div class="banner bad">Below the floor price: ${d.below_floor.join(', ')}</div>` : ''}
      ${d.check.length ? html`<div class="banner warn">Check before issuing: ${d.check.join(', ')}</div>` : ''}
      ${d.lines.length ? table([
        ['Item', (x) => html`${x.sku}<div class="muted">${x.description}</div>`], ['Qty', (x) => `${Number(x.quantity)} ${x.unit}`, 'num'],
        ['Price', (x) => money(x.unit_price), 'num'], ['Disc.', (x) => `${Number(x.discount_percent)}%`, 'num'],
        ['Tax', (x) => (x.tax_rate === null ? 'to confirm' : `${Number(x.tax_rate)}%`), 'num'], ['Net', (x) => money(x.net_amount), 'num'],
      ], d.lines) : ''}
      <p><strong>Total ${money(d.grand_total, d.currency)}</strong> <span class="muted">net ${money(d.net_total)}, tax ${money(d.tax_total)}</span></p>`,
    docButtons(d)))}
    ${open ? button('newDoc', 'New proposal or quotation', {}, 'primary') : ''}`, {
    meeting: () => addMeeting({ opportunity_id: Number(id) }, `Meeting with ${o.account_name}`),
    requirement: ({ id: rid }) => {
      const r = o.requirement_records.find((x) => x.id === rid) ?? {};
      ask('What they need', clearable([
        { name: 'description', label: 'Requirement', type: 'textarea', required: true, value: r.description },
        { name: 'category', label: 'About', required: true, value: r.category ?? 'general', options: ['general', 'technical', 'safety', 'regulatory', 'commercial', 'schedule', 'quality', 'documentation'] },
        { name: 'is_essential', label: 'Essential', type: 'checkbox', value: r.is_essential ?? true },
        { name: 'source', label: 'Who said so, and where', required: true, value: r.source },
        { name: 'can_meet', label: 'Can we meet it?', required: true, value: r.can_meet ?? 'to_check', options: ['to_check', 'yes', 'partly', 'no'] },
        { name: 'basis', label: 'Why we believe that', type: 'textarea', value: r.basis, hint: 'Needed for every answer except to check.' },
      ]), (v) => (rid ? change('patch', `/needs/${rid}`, v) : change('post', '/needs', { ...v, opportunity_id: Number(id) })));
    },
    site: ({ id: sid }) => ask('Site assessment', clearable(siteFields(o.site_assessments.find((x) => x.id === sid))),
      (v) => (sid ? change('patch', `/sites/${sid}`, v) : change('post', `/opportunities/${id}/sites`, v))),
    conclude: ({ id: sid }) => form('Can this site be worked on?', [
      { name: 'outcome', label: 'Conclusion', required: true, options: ['suitable', 'suitable_with_conditions', 'not_suitable'] },
      { name: 'note', label: 'Reasons and conditions', type: 'textarea', required: true },
    ], 'post', `/sites/${sid}/outcome`),
    edit: () => ask('Edit opportunity', clearable([
      { name: 'name', label: 'Name', required: true, value: o.name },
      { name: 'owner_id', label: 'Owner', options: owners, whole: true, value: o.owner_id },
      { name: 'expected_value', label: 'Expected value', value: o.expected_value },
      { name: 'probability', label: 'Probability (%)', type: 'number', whole: true, required: true, value: o.probability },
      { name: 'expected_close_on', label: 'Expected close', type: 'date', value: o.expected_close_on },
      { name: 'requirements', label: 'Requirements', type: 'textarea', value: o.requirements },
      { name: 'feasibility', label: 'Technical feasibility', required: true, value: o.feasibility, options: ['not_assessed', 'feasible', 'feasible_with_work', 'not_feasible'] },
      { name: 'feasibility_note', label: 'Feasibility note', type: 'textarea', value: o.feasibility_note },
      { name: 'site_survey', label: 'Site survey', type: 'textarea', value: o.site_survey },
      { name: 'pilot_requirements', label: 'Pilot requirements', type: 'textarea', value: o.pilot_requirements },
      { name: 'competitors', label: 'Competitors', type: 'textarea', value: o.competitors },
    ]), (v) => change('patch', `/opportunities/${id}`, { ...v, version: o.version })),
    stage: () => form('Move stage', [
      { name: 'stage', label: 'Stage', required: true, value: o.stage, options: [...STAGES, 'nurture', 'lost'] },
      { name: 'reason', label: 'Reason', hint: 'Needed for nurture and lost.' },
    ], 'post', `/opportunities/${id}/stage`),
    newDoc: () => form('New document', docFields(), 'post', `/opportunities/${id}/documents`),
    editDoc: ({ id: d }) => form('Edit document', clearable(docFields(doc(d))), 'patch', `/documents/${d}`),
    line: ({ id: d }) => ask('Add line', [
      { name: 'product_id', label: 'Product', required: true, whole: true, options },
      { name: 'quantity', label: 'Quantity', required: true, value: '1' },
      { name: 'unit_price', label: 'Unit price', hint: 'Leave empty for the list price.' },
      { name: 'discount_percent', label: 'Discount (%)' },
      { name: 'description', label: 'Description' },
    ], (v) => change('patch', `/documents/${d}`, { lines: [...kept(doc(d)), v] })),
    clear: ({ id: d }) => change('patch', `/documents/${d}`, { lines: [] }),
    requestIssue: ({ id: d }) => change('post', `/documents/${d}/request-issue`, undefined, 'Sent for approval'),
    issue: ({ id: d }) => change('post', `/documents/${d}/issue`, undefined, 'Issued'),
    answer: ({ id: d }) => ask('What did the customer say?', [
      { name: 'answer', label: 'Answer', required: true, options: ['accepted', 'declined'] },
      { name: 'evidence', label: 'How do we know?', type: 'textarea', required: true },
    ], ({ answer, evidence }) => change('post', `/documents/${d}/answer`, { accepted: answer === 'accepted', evidence })),
    revise: ({ id: d }) => {
      const old = doc(d);
      return change('post', `/opportunities/${id}/documents`, {
        kind: old.kind, title: old.title, scope: old.scope, exclusions: old.exclusions, payment_terms: old.payment_terms,
        delivery_estimate: old.delivery_estimate, valid_until: old.valid_until, revises_id: d, lines: kept(old),
      }, 'New version drafted');
    },
    order: ({ id: d }) => form('Record the customer\'s purchase order', [
      { name: 'po_number', label: 'Purchase order number', required: true },
      { name: 'po_date', label: 'Date', type: 'date', required: true },
      { name: 'amount', label: 'Amount on the order', required: true, hint: 'Must equal the document total.' },
      { name: 'po_evidence', label: 'Where the signed order is filed', required: true },
      { name: 'deliver_by', label: 'Deliver by', type: 'date' },
    ], 'post', `/documents/${d}/order`, 'Record order'),
    pdf: ({ id: d }) => download(`${S}/documents/${d}/pdf`, `${doc(d).number}.pdf`),
  });
}

/* -- orders ------------------------------------------------------------------------ */

async function renderOrders(host, nav) {
  const { items } = await api.get(`${S}/orders`, { limit: 500 });
  const step = { recorded: 'confirmed', confirmed: 'delivered', delivered: 'accepted' };
  show(host, html`${nav}${panel('Customer orders', table([
    ['Purchase order', (o) => html`${o.po_number}<div class="muted">${o.account_name}, ${o.document_number}</div>`],
    ['State', (o) => pill(o.state)], ['Amount', (o) => money(o.amount, o.currency), 'num'], ['Deliver by', (o) => o.deliver_by],
    ['', (o) => html`<div class="inline-actions">
      ${step[o.state] ? button('next', `Mark ${step[o.state]}`, { id: o.id, state: step[o.state] }) : ''}
      ${o.state === 'confirmed' ? button('erp', 'Send to ERPNext', { id: o.id }, 'small primary') : ''}
      ${o.state === 'confirmed' && can('procurement.write') ? button('supply', 'Check stock', { id: o.id }) : ''}</div>`],
  ], items, 'No orders yet. An order is recorded against an accepted quotation.'))}`, {
    next: ({ id, state }) => ask(`Mark ${state}`, [
      { name: 'note', label: state === 'accepted' ? 'Evidence of acceptance' : 'Note', type: 'textarea', required: state === 'accepted' },
    ], (v) => change('post', `/orders/${id}/state`, { ...v, state })),
    erp: async ({ id }) => {
      const made = await api.post(`/api/erp/orders/${id}/handoff`);
      toast('Drafted in ERPNext');
      window.location.hash = `#/erp/Sales Order/${encodeURIComponent(made['Sales Order'])}`;
    },
    supply: async ({ id }) => {
      const plan = await api.post(`/api/erp/orders/${id}/plan-supply`);
      const list = (rows) => rows.map((r) => `${Number(r.qty)} × ${r.item_code}`).join(', ');
      const parts = [
        plan.to_buy.length && `To buy: ${list(plan.to_buy)} (${plan.material_request})`,
        plan.to_make.length && `To make: ${list(plan.to_make)}`,
      ].filter(Boolean);
      toast(parts.join('. ') || 'Stock covers this order');
    },
  });
}

/* -- messages ------------------------------------------------------------------------- */

async function renderMessages(host, nav) {
  const { items } = await api.get(`${S}/messages`, { limit: 200 });
  const list = messageList(items, S, mayApprove('sales'), 'No messages. Open an account and choose Write beside a person.');
  show(host, html`${nav}${list.markup}`, list.actions);
}

/* -- tenders ------------------------------------------------------------------------------ */

const tenderFields = (v = {}) => [
  { name: 'reference', label: 'Reference', required: true, value: v.reference },
  { name: 'title', label: 'Title', required: true, value: v.title },
  { name: 'buyer', label: 'Buyer', required: true, value: v.buyer },
  { name: 'closes_on', label: 'Closes on', type: 'date', value: v.closes_on },
  { name: 'clarification_by', label: 'Questions by', type: 'date', value: v.clarification_by },
  { name: 'estimated_value', label: 'Estimated value', value: v.estimated_value },
  { name: 'emd_amount', label: 'Earnest money', value: v.emd_amount },
  { name: 'tender_fee', label: 'Tender fee', value: v.tender_fee },
  { name: 'submission_route', label: 'How to submit', value: v.submission_route },
  { name: 'scope', label: 'Scope', type: 'textarea', value: v.scope },
  ...sourceFields(v),
];
const TENDER_MOVES = {
  identified: ['assessed', 'not_bidding'], assessed: ['bidding', 'not_bidding'],
  bidding: ['submitted', 'not_bidding'], submitted: ['awarded', 'not_awarded'],
};

async function renderTenders(host, nav) {
  const [{ items }, { items: held }] = await Promise.all([
    api.get(`${S}/tenders`, { limit: 200 }), api.get(`${S}/capabilities`),
  ]);
  show(host, html`${nav}
    <div class="panel-head"><p class="muted">Bids are submitted by a person on the buyer's own portal, never from here.</p>
      <div class="inline-actions">${button('read', 'Read from text')}${button('add', 'Add tender', {}, 'primary')}</div></div>
    ${items.length ? items.map((t) => panel(html`${t.title} ${pill(t.state)}`, html`
      <p>${t.buyer}, ${t.reference} ${sourceLink(t)}</p>
      <p>${pill(t.assessment.verdict)} ${t.assessment.reason}</p>
      ${facts([
        ['Closes', t.closes_on && `${t.closes_on} (${t.assessment.days_left} days)`], ['Questions by', t.clarification_by],
        ['Estimated value', t.estimated_value && money(t.estimated_value, t.currency)],
        ['Cash needed to bid', money(t.assessment.cash_needed_to_bid, t.currency)], ['How to submit', t.submission_route],
        ['Outcome', t.award_information],
      ])}
      ${table([
        ['Requirement', (r) => html`${r.text}<div class="muted">${words(r.kind)}${r.is_mandatory ? ', mandatory' : ''}</div>`],
        ['Met', (r) => pill(r.met)],
        ['Shown by', (r) => r.capability && html`${r.capability}<div class="muted">${r.evidence}</div>`],
        ['', (r) => html`<div class="inline-actions">${button('match', 'Match', { id: r.id })}${button('rule', 'Not met', { id: r.id })}</div>`],
      ], t.assessment.requirements, 'No requirements recorded, so there is nothing to decide on yet.')}`,
    html`<div class="inline-actions">${button('need', 'Add requirement', { id: t.id })}
      ${TENDER_MOVES[t.state] ? button('move', 'Decide', { id: t.id, state: t.state }) : ''}</div>`))
      : html`<p class="empty">No tenders yet.</p>`}`, {
    add: () => form('Add tender', tenderFields(), 'post', '/tenders'),
    read: () => ask('Read a tender notice', [
      { name: 'text', label: 'Paste the text', type: 'textarea', required: true, hint: 'Only labelled lines are read. Check every value against the notice.' },
    ], async (v) => {
      const { suggestions } = await api.post(`${S}/tenders/read`, v);
      const found = Object.fromEntries(Object.entries(suggestions).map(([k, s]) => [k, s.value]));
      setTimeout(() => form('Check and add tender', tenderFields(found), 'post', '/tenders'));
    }, 'Read'),
    need: ({ id }) => form('Add requirement', [
      { name: 'text', label: 'Requirement', type: 'textarea', required: true },
      { name: 'kind', label: 'Type', required: true, options: ['eligibility', 'technical', 'financial', 'document'] },
      { name: 'is_mandatory', label: 'Mandatory', type: 'checkbox', value: true },
      { name: 'capability_id', label: 'What shows we meet it', whole: true, options: held.map((c) => [c.id, c.name]) },
    ], 'post', `/tenders/${id}/requirements`),
    match: ({ id }) => ask('Match to a capability', [
      { name: 'capability_id', label: 'Capability', required: true, whole: true, options: held.map((c) => [c.id, c.name]) },
    ], (v) => change('patch', `/requirements/${id}`, { ...v, ruled_out: false })),
    rule: ({ id }) => change('patch', `/requirements/${id}`, { ruled_out: true }),
    move: ({ id, state }) => form('Decide', [
      { name: 'state', label: 'Mark as', required: true, options: TENDER_MOVES[state] },
      { name: 'note', label: 'Reason or evidence', type: 'textarea', required: true },
    ], 'post', `/tenders/${id}/state`),
  });
}

/* -- products, capabilities, segments ---------------------------------------------------------- */

const verified = (x) => (x.verified_at ? html`${x.verified_by}<div class="muted">${date(x.verified_at)}</div>` : pill('unverified'));

async function renderProducts(host, nav) {
  const { items } = await api.get(`${S}/products`);
  const manager = can('sales.approve');
  const fields = (p = {}) => [
    ...(p.id ? [] : [{ name: 'sku', label: 'Code', required: true }]),
    { name: 'name', label: 'Name', required: true, value: p.name },
    { name: 'description', label: 'Description', type: 'textarea', value: p.description },
    { name: 'is_service', label: 'This is a service', type: 'checkbox', value: p.is_service },
    { name: 'hsn_sac', label: 'HSN or SAC', value: p.hsn_sac },
    { name: 'list_price', label: 'List price', value: p.list_price },
    { name: 'floor_price', label: 'Floor price', value: p.floor_price, hint: 'Quoting below this is flagged to the approver.' },
    { name: 'tax_rate', label: 'GST rate (%)', value: p.tax_rate, hint: 'Enter it once your accountant has confirmed it. Quotations wait until then.' },
  ];
  show(host, html`${nav}${manager ? button('add', 'Add product', {}, 'primary') : ''}
    ${items.map((p) => panel(`${p.sku} ${p.name}`, html`${facts([
      ['List price', p.list_price && money(p.list_price, p.currency)], ['Floor', p.floor_price && money(p.floor_price, p.currency)],
      ['GST', p.tax_rate === null ? pill('unverified') : `${Number(p.tax_rate)}%`], ['HSN/SAC', p.hsn_sac], ['Description', p.description],
    ])}<h3>Claims</h3>${table([
      ['Statement', (c) => c.statement], ['Evidence', (c) => c.evidence], ['Verified', verified],
      ['', (c) => (manager && !c.verified_at ? button('verify', 'Verify', { id: c.id }) : '')],
    ], p.claims, 'Only verified claims appear in proposals and messages.')}`,
    html`<div class="inline-actions">${button('claim', 'Add claim', { id: p.id })}${manager ? button('edit', 'Edit', { id: p.id }) : ''}</div>`))}
    ${items.length ? '' : html`<p class="empty">No products yet. A sales manager can add them.</p>`}`, {
    add: () => form('Add product', fields(), 'post', '/products'),
    edit: ({ id }) => form('Edit product', clearable(fields(items.find((p) => p.id === id))), 'patch', `/products/${id}`),
    claim: ({ id }) => form('Add claim', [
      { name: 'statement', label: 'Statement', type: 'textarea', required: true },
      { name: 'evidence', label: 'Evidence', type: 'textarea', hint: 'A test report or certificate. Needed before it can be verified.' },
    ], 'post', `/products/${id}/claims`),
    verify: ({ id }) => change('post', `/claims/${id}/verify`),
  });
}

async function renderCapabilities(host, nav) {
  const { items } = await api.get(`${S}/capabilities`);
  show(host, html`${nav}${panel('What we can prove', table([
    ['Name', (c) => html`${c.name}<div class="muted">${c.kind}</div>`], ['Evidence', (c) => c.evidence],
    ['Valid until', (c) => c.valid_until], ['Verified', verified],
    ['', (c) => (can('sales.approve') && !c.verified_at ? button('verify', 'Verify', { id: c.id }) : '')],
  ], items, 'Registrations, certificates and turnover used to answer tender requirements.'), button('add', 'Add', {}, 'primary'))}`, {
    add: () => form('Add capability', [
      { name: 'name', label: 'Name', required: true },
      { name: 'kind', label: 'Type', required: true, options: ['registration', 'certification', 'capability', 'turnover', 'experience'] },
      { name: 'evidence', label: 'Evidence', type: 'textarea' },
      { name: 'valid_until', label: 'Valid until', type: 'date' },
    ], 'post', '/capabilities'),
    verify: ({ id }) => change('post', `/capabilities/${id}/verify`),
  });
}

async function renderSegments(host, nav) {
  const { items } = await api.get(`${S}/segments`);
  const list = (text) => text.split(',').map((x) => x.trim()).filter(Boolean);
  const fields = (v = {}) => [
    { name: 'name', label: 'Name', required: true, value: v.name },
    { name: 'application', label: 'What we would do for them', required: true, value: v.application },
    { name: 'search_terms', label: 'Search terms, separated by commas', required: true, value: v.search_terms?.join(', ') },
    { name: 'geographies', label: 'Places, separated by commas', required: true, value: v.geographies?.join(', ') },
  ];
  const tidy = (v) => ({ ...v, search_terms: list(v.search_terms), geographies: list(v.geographies) });
  show(host, html`${nav}${panel('Customer segments', table([
    ['Segment', (s) => html`${s.name}<div class="muted">${s.application}</div>`],
    ['Search for', (s) => s.search_terms.join(', ')], ['Where', (s) => s.geographies.join(', ')],
    ['Last search', (s) => s.last_searched_at && html`${dateTime(s.last_searched_at)}<div class="muted">${String(s.last_result?.found ?? 0)} found</div>`],
    ['', (s) => html`<div class="inline-actions">${s.is_active ? button('find', 'Find companies', { id: s.id }) : pill('off')}
      ${button('edit', 'Edit', { id: s.id })}${button('toggle', s.is_active ? 'Turn off' : 'Turn on', { id: s.id, is_active: !s.is_active })}</div>`],
  ], items, 'Describe who might buy, or start from the ready-made list.'), html`<div class="inline-actions">
    ${button('starters', 'Add ready-made segments')}${button('add', 'Add segment', {}, 'primary')}</div>`)}
    <p class="hint">Each search covers the next few combinations of term and place. Companies arrive as unverified leads
      with the page they came from. People are never invented: open a company and read its website.</p>`, {
    add: () => ask('Add segment', fields(), (v) => change('post', '/segments', tidy(v))),
    edit: ({ id }) => ask('Edit segment', fields(items.find((s) => s.id === id)), (v) => change('patch', `/segments/${id}`, tidy(v))),
    toggle: ({ id, is_active }) => change('patch', `/segments/${id}`, { is_active }),
    starters: () => ask('Add ready-made segments', [
      { name: 'geographies', label: 'Places, separated by commas', required: true, value: 'India' },
    ], (v) => change('post', '/segments/starters', { geographies: list(v.geographies) })),
    find: async ({ id }) => {
      const r = await api.post(`${S}/segments/${id}/discover`);
      toast(`${r.created.length} companies added as unverified leads. ${r.errors.length ? `${r.errors.length} searches failed.` : ''}`,
        r.errors.length ? 'bad' : 'ok');
      reload();
    },
  });
}
