/* Email campaigns to customers and investors, and the do-not-contact list. */

import { api, dateTime, money } from '../api.js';
import { state as app, toast } from '../app.js';
import { mayApprove, settle, unsettled } from '../outreach.js';
import { ask, button, can, facts, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';

const AREA = { customers: 'sales', investors: 'fundraising' };
const BASE = { customers: '/api/sales', investors: '/api/fundraising' };
const STAGES = {
  customers: ['discovered', 'enriched', 'qualified', 'contacted', 'engaged', 'nurture'],
  investors: ['discovered', 'research', 'qualified', 'prioritised', 'intro_requested', 'ready_to_contact', 'contacted', 'meeting'],
};

export async function renderCampaigns(host, [id] = []) {
  if (id === 'do_not_contact') await renderSuppressions(host);
  else if (id === 'sending_mode') await renderModes(host);
  else if (Number(id)) await renderCampaign(host, id);
  else await renderList(host);
}

const nav = (tab) => html`<h1>Email campaigns</h1>${subtabs('campaigns', ['all', 'sending_mode', 'do_not_contact'], tab)}`;

/* -- the text ----------------------------------------------------------------- */

const stepFields = (steps = []) => Array.from({ length: Math.max(3, steps.length + 1) }, (_, i) => [
  ...(i ? [{ name: `wait_${i}`, label: `Message ${i + 1}: days after the one before`, type: 'number', value: steps[i]?.wait_days ?? 5 }] : []),
  { name: `subject_${i}`, label: `Message ${i + 1}: subject`, value: steps[i]?.subject, required: i === 0,
    hint: i ? 'Leave empty to continue the same conversation.' : '' },
  { name: `body_${i}`, label: `Message ${i + 1}: text`, type: 'textarea', value: steps[i]?.body, required: i === 0,
    hint: i ? 'Leave empty if this message is not needed.' : 'The greeting, your name and how to opt out are added for you.' },
]).flat();

function stepsOf(values) {
  const steps = [];
  for (let i = 0; i < 12; i += 1) {
    if (values[`body_${i}`]) {
      steps.push({ body: values[`body_${i}`], subject: values[`subject_${i}`] ?? null, wait_days: Number(values[`wait_${i}`] ?? 0) });
    }
  }
  return steps;
}

const fieldHelp = (fields) => html`<details><summary>Fields you can use in the text</summary>
  ${facts(Object.entries(fields).map(([name, what]) => [`{{${name}}}`, what]))}</details>`;

/* -- all campaigns --------------------------------------------------------------- */

async function renderList(host) {
  const [{ items }, templates] = await Promise.all([api.get('/api/campaigns'), api.get('/api/campaigns/templates')]);
  const audiences = Object.keys(templates).filter((a) => can(`${AREA[a]}.write`));
  const choices = audiences.flatMap((a) => templates[a].templates.map((t, i) => [`${a}:${i}`, `To ${a}: ${t.name}`]));
  show(host, html`${nav('all')}${panel('Campaigns', table([
    ['Campaign', (c) => html`<a href="#/campaigns/${String(c.id)}">${c.name}</a><div class="muted">to ${c.audience}</div>`],
    ['State', (c) => pill(c.state)], ['People', (c) => String(c.people), 'num'],
    ['Written to', (c) => c.results && String(c.results.reached), 'num'],
    ['Replied', (c) => c.results && String(c.results.replied), 'num'],
    ['Interested', (c) => c.results && String(c.results.interested), 'num'],
    ['Bounced', (c) => c.results && String(c.results.bounced), 'num'],
    ['Started', (c) => c.started_at && dateTime(c.started_at)],
  ], items, 'No campaigns yet.'), choices.length ? button('add', 'New campaign', {}, 'primary') : '')}
    <p class="hint">A campaign writes to people already in the pipeline. An approver sees every message before the first
      one goes. A few go out each working day, and a reply stops the rest for that person.</p>`, {
    add: () => ask('New campaign', [
      { name: 'name', label: 'Name, seen only by you', required: true },
      { name: 'start', label: 'Start from', required: true, options: choices, hint: 'You can change the text on the next page.' },
    ], async ({ name, start }) => {
      const [audience, index] = start.split(':');
      const body = { name, audience, sender_name: app.me.full_name ?? app.me.name, steps: templates[audience].templates[index].steps, then_nurture: templates[audience].templates[index].then_nurture ?? false };
      if (audience === 'investors') body.round_id = await chooseRound();
      const made = await api.post('/api/campaigns', body);
      window.location.hash = `#/campaigns/${made.id}`;
    }, 'Create'),
  });
}

/** The round an investor campaign is for: the open one, or the newest. */
async function chooseRound() {
  const { items } = await api.get('/api/fundraising/rounds');
  const open = items.filter((r) => r.status !== 'closed');
  if (!open.length) throw new Error('Add a fundraising round first');
  if (open.length === 1) return open[0].id;
  return new Promise((resolve, reject) => {
    ask('Which round?', [{ name: 'id', label: 'Round', required: true, whole: true, options: open.map((r) => [r.id, r.name]) }],
      async (v) => resolve(v.id), 'Choose');
    document.querySelector('dialog:last-of-type').addEventListener('close', () => reject(new Error('Choose a round')));
  });
}

/* -- one campaign ------------------------------------------------------------------ */

async function renderCampaign(host, id) {
  const url = `/api/campaigns/${id}`;
  const [c, templates] = await Promise.all([api.get(url), api.get('/api/campaigns/templates')]);
  const area = AREA[c.audience];
  const writer = can(`${area}.write`);
  const approver = mayApprove(area);
  const draft = c.state === 'draft';
  const problems = c.people.filter((p) => p.problem);
  const act = async (path, body, done) => {
    await api.post(`${url}/${path}`, body);
    if (done) toast(done);
    reload();
  };
  const why = (title, path) => ask(title, [{ name: 'reason', label: 'Reason', required: true }], (v) => act(path, v));

  const steps = html`<div class="inline-actions">
    ${writer && draft ? html`${button('edit', 'Edit')}${button('enrol', 'Add people by itself')}${button('submit', 'Request approval', {}, 'small primary')}` : ''}
    ${writer && c.state === 'pending_approval' ? html`${button('reopen', 'Change it')}${button('start', 'Start', {}, 'small primary')}` : ''}
    ${writer && c.state === 'active' ? button('pause', 'Pause') : ''}
    ${approver && c.state === 'paused' ? button('resume', 'Resume', {}, 'small primary') : ''}
    ${writer && !['finished', 'cancelled'].includes(c.state) ? button('cancel', 'Cancel campaign') : ''}</div>`;

  const r = c.results;
  show(host, html`${nav('all')}
    ${c.paused_reason && c.state === 'paused' ? html`<div class="banner warn">Paused: ${c.paused_reason}</div>` : ''}
    ${panel(html`${c.name} ${pill(c.state)}`, html`${facts([
      ['To', c.audience], ['Signed by', c.sender_name], ['Most new messages a day', String(c.daily_limit)],
      ['Made by', c.created_by], ['Approved by', c.approved_by],
      ['If nobody answers', c.then_nurture ? 'Move them to nurture a week after the last message' : 'Leave them where they are'],
      ['Adds people by itself', c.auto_enrol ? enrolment(c) : 'No'], ['Started', c.started_at && dateTime(c.started_at)],
    ])}${c.state === 'pending_approval' ? html`<p class="muted">An approver decides in their Inbox. Then press Start.</p>` : ''}`, steps)}
    ${c.started_at ? panel('Results', html`<div class="grid cols-3">${[
      ['Written to', r.reached, `${r.sent} messages in all`], ['Replied', r.replied, `${r.interested} interested`],
      ['Bounced', r.bounced, `${r.opted_out} opted out`],
    ].map(([label, value, sub]) => html`<div class="metric"><div class="label">${label}</div>
      <div class="value">${String(value)}</div><div class="sub">${sub}</div></div>`)}</div>${outcomes(c, r)}`) : ''}
    ${panel('Messages', html`${c.steps.map((s) => html`<h3>${s.position === 1 ? 'First' : `Then after ${s.wait_days} days`}${s.subject ? `: ${s.subject}` : ''}</h3>
      <pre class="output">${s.body}</pre>`)}${draft ? fieldHelp(templates[c.audience].fields) : ''}`)}
    ${panel(`People (${c.people.length})`, html`
      ${draft && problems.length ? html`<p class="error">${problems.length} cannot be written to as things stand. Fix the record or remove them.</p>` : ''}
      ${table([
        ['Person', (p) => html`${p.name} ${p.is_automatic ? pill('added by itself') : ''}<div class="muted">${p.organisation} · ${p.email}</div>`],
        ['State', (p) => html`${pill(p.state)}<div class="muted">${p.stopped_reason}</div>`],
        ['Their messages', (p) => html`${p.problem ? html`<div class="error">${p.problem}</div>` : ''}${p.messages.map((m) => html`<details>
          <summary>${m.subject} ${m.state ? pill(m.state) : ''}</summary><pre class="output">${m.body}</pre></details>
          ${m.dispatch && unsettled(m) ? button('settle', 'Did it go out?', { id: m.id }) : ''}`)}`],
        ['', (p) => writer && draft && html`<div class="inline-actions">${button('note', p.note ? 'Edit note' : 'Add note', { id: p.id })}
          ${button('suggest', 'Suggest', { id: p.id })}${button('remove', 'Remove', { id: p.id })}</div>`],
      ], c.people, 'Nobody yet.')}`, writer && draft ? button('choose', 'Add people', {}, 'primary') : '')}`, {
    edit: () => ask('Edit campaign', [
      { name: 'name', label: 'Name, seen only by you', required: true, value: c.name },
      { name: 'sender_name', label: 'Signed by', required: true, value: c.sender_name },
      { name: 'daily_limit', label: 'Most new messages a day', type: 'number', required: true, whole: true, value: c.daily_limit },
      { name: 'then_nurture', label: 'Move people who never answer to nurture', type: 'checkbox', value: c.then_nurture },
      ...stepFields(c.steps),
    ], async (v) => {
      await api.patch(url, { name: v.name, sender_name: v.sender_name, daily_limit: v.daily_limit, then_nurture: v.then_nurture, steps: stepsOf(v) });
      reload();
    }),
    enrol: async () => {
      const kinds = c.audience === 'investors' ? KINDS.map((k) => [k, words(k)])
        : (await api.get('/api/sales/segments')).items.map((g) => [g.id, g.name]);
      ask('Add people by itself', [
        { name: 'auto_enrol', label: 'Add people who meet these conditions, without showing each message to an approver', type: 'checkbox', value: c.auto_enrol,
          hint: 'Works only while controlled sending is on. The approver sees the text and these conditions.' },
        { name: 'enrol_stages', label: 'At these stages', type: 'checks', text: true, value: c.enrol_stages ?? [], options: STAGES[c.audience].map((s) => [s, words(s)]) },
        { name: 'enrol_kinds', label: c.audience === 'investors' ? 'These kinds of investor, or none for all' : 'In these segments, or none for all',
          type: 'checks', text: c.audience === 'investors', value: c.enrol_kinds ?? [], options: kinds },
        { name: 'enrol_min_score', label: 'With at least this score', type: 'number', whole: true, clear: true, value: c.enrol_min_score },
        { name: 'enrol_limit', label: 'Add at most, in all', type: 'number', whole: true, clear: true, value: c.enrol_limit },
        { name: 'enrol_until', label: 'Until', type: 'date', clear: true, value: c.enrol_until },
      ], async (v) => {
        await api.patch(url, v);
        reload();
      });
    },
    submit: () => act('submit', undefined, 'Sent for approval'),
    reopen: () => act('reopen', undefined, 'Back to draft. It needs approval again.'),
    start: () => act('start', undefined, 'Started. Messages go out in working hours.'),
    pause: () => why('Pause this campaign', 'pause'),
    resume: () => act('resume', undefined, 'Resumed'),
    cancel: () => why('Cancel this campaign', 'cancel'),
    settle: ({ id: mid }) => settle(BASE[c.audience], mid),
    remove: async ({ id: pid }) => {
      await api.del(`${url}/people/${pid}`);
      reload();
    },
    note: ({ id: pid }) => ask('A sentence for this person', [
      { name: 'note', label: 'Used where the text says {{note}}', type: 'textarea', value: c.people.find((p) => p.id === pid).note },
    ], async (v) => {
      await api.put(`${url}/people/${pid}/note`, { note: v.note ?? '' });
      reload();
    }),
    suggest: ({ id: pid }) => act(`people/${pid}/suggest-note`, undefined, 'Suggested from our records. Check it before asking for approval.'),
    choose: () => choosePeople(c, url),
  });
}

const KINDS = ['vc', 'corporate_vc', 'angel', 'angel_network', 'family_office', 'accelerator', 'government_fund', 'private_equity'];

const enrolment = (c) => html`Up to ${String(c.enrol_limit)}, until ${c.enrol_until}, from ${(c.enrol_stages ?? []).map(words).join(', ')}
  ${c.enrol_min_score ? `with a score of ${c.enrol_min_score} or more` : ''}`;

function outcomes(c, r) {
  const sums = (rows) => rows.map((o) => `${o.count ?? words(o.status)}: ${money(o.amount, o.currency)}`).join(', ');
  return facts(c.audience === 'customers' ? [
    ['Became opportunities', String(r.opportunities ?? 0)], ['Purchase orders', sums(r.orders ?? [])],
  ] : [
    ['Met', String(r.met)], ['Reached diligence', String(r.in_diligence)], ['Commitments', sums(r.commitments ?? [])],
  ]);
}

async function choosePeople(c, url) {
  const stages = STAGES[c.audience].map((s) => `stage=${s}`).join('&');
  const { items } = await api.get(`${url}/candidates?${stages}`);
  const already = new Set(c.people.map((p) => p.person_id));
  const free = items.filter((p) => !p.problem && !already.has(p.person_id));
  const blocked = items.filter((p) => p.problem && !already.has(p.person_id));
  if (!free.length) {
    ask('Nobody can be added', [{
      name: 'why', label: blocked.length ? 'What stands in the way' : 'Why', type: 'textarea',
      value: blocked.map((p) => `${p.name}, ${p.organisation}: ${p.problem}`).join('\n')
        || 'There is nobody with an email address in this pipeline yet.',
    }], async () => {}, 'Close');
    return;
  }
  ask('Add people', [
    { name: 'people', label: `${free.length} can be written to`, type: 'checks',
      options: free.map((p) => [p.person_id, `${p.name}, ${p.organisation} (${words(p.stage)})`]) },
    ...(blocked.length ? [{ name: 'why', label: `${blocked.length} cannot`, type: 'textarea',
      value: blocked.map((p) => `${p.name}, ${p.organisation}: ${p.problem}`).join('\n') }] : []),
  ], async (v) => {
    if (!v.people.length) throw new Error('Choose at least one person');
    const chosen = free.filter((p) => v.people.includes(p.person_id));
    await api.post(`${url}/people`, { people: chosen.map((p) => ({ person_id: p.person_id, about_id: p.about_id })) });
    reload();
  }, 'Add');
}

/* -- how far sending may go by itself ---------------------------------------------- */

const MODES = {
  draft_only: ['Draft only', 'Nothing is sent from here. Approved messages can be put in Gmail drafts for you to send.'],
  approval: ['Approval required', 'A person approves the exact text of every message. This is the default.'],
  controlled: ['Controlled automation', 'An approved campaign may also add people who meet its conditions and send them its approved text, a few a day.'],
};

async function renderModes(host) {
  const [{ items }, approvals] = await Promise.all([api.get('/api/sending-modes'), api.get('/api/approvals', { state: 'approved' })]);
  const ready = (area) => approvals.items.find((a) => a.action === 'sending.autonomy' && a.subject_id === area);
  show(host, html`${nav('sending_mode')}${items.map((p) => panel(html`${words(p.area)} ${pill(p.mode)}`, html`
      <p>${MODES[p.mode][1]}</p>${facts([
        ['New people a day at most', p.mode === 'controlled' && String(p.new_people_a_day)],
        ['Changed by', p.changed_by && `${p.changed_by}, ${dateTime(p.changed_at)}`], ['Reason', p.reason],
      ])}`, can(`${p.area}.write`) ? html`<div class="inline-actions">${button('change', 'Change', { id: p.area })}
        ${ready(p.area) ? button('enact', 'Turn on, now approved', { id: p.area }, 'small primary') : ''}</div>` : ''))}
    <p class="hint">In every mode, nobody is written to without a checked address and a recorded basis, and anyone who opted out, bounced or
      answered is left alone. Daily limits, working hours and the gaps between messages always apply.</p>`, {
    change: ({ id: area }) => ask(`Sending for ${area}`, [
      { name: 'mode', label: 'Mode', required: true, options: Object.entries(MODES).map(([k, [label]]) => [k, label]) },
      { name: 'new_people_a_day', label: 'Controlled only: new people a day at most, up to 25', type: 'number', whole: true, required: true, value: 5 },
      { name: 'reason', label: 'Why', required: true },
    ], async (v) => {
      const done = await api.post(`/api/sending-modes/${area}`, v);
      toast(done.approval ? 'Someone else now has to approve this in their Inbox' : 'Changed');
      reload();
    }),
    enact: async ({ id: area }) => {
      const limit = Number(/up to (\d+) new/.exec(ready(area).summary)[1]);
      await api.post(`/api/sending-modes/${area}/enact`, { new_people_a_day: limit });
      toast('Controlled sending is on');
      reload();
    },
  });
}

/* -- do not contact ------------------------------------------------------------------ */

async function renderSuppressions(host) {
  const { items, total } = await api.get('/api/suppressions', { limit: 500 });
  const approver = mayApprove('sales') || mayApprove('fundraising');
  const writer = can('sales.write') || can('fundraising.write');
  show(host, html`${nav('do_not_contact')}${panel(`Do not contact (${total})`, table([
    ['Who', (s) => html`${s.normalized_value}<div class="muted">${words(s.scope)}</div>`],
    ['Why', (s) => s.reason], ['Source', (s) => words(s.source)], ['Since', (s) => dateTime(s.created_at)],
    ['', (s) => approver && s.source !== 'unsubscribe' && button('lift', 'Allow again', { id: s.id })],
  ], items, 'Nobody has opted out.'), writer ? button('add', 'Add', {}, 'primary') : '')}`, {
    add: () => ask('Do not contact', [
      { name: 'scope', label: 'Applies to', required: true, options: [['email', 'One email address'], ['domain', 'Everyone at a domain']] },
      { name: 'value', label: 'Address or domain', required: true },
      { name: 'reason', label: 'Reason', required: true },
    ], async (v) => {
      await api.post('/api/suppressions', v);
      reload();
    }),
    lift: ({ id }) => ask('Allow contact again', [{ name: 'reason', label: 'Reason', required: true }], async (v) => {
      await api.post(`/api/suppressions/${id}/lift`, v);
      reload();
    }),
  });
}
