/* Email campaigns to customers and investors, and the do-not-contact list. */

import { api, dateTime, money } from '../api.js';
import { state as app, toast } from '../app.js';
import { mayApprove, settle, unsettled } from '../outreach.js';
import { ask, button, can, facts, html, panel, pill, raw, reload, show, subtabs, table, words } from '../ui.js';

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
  const [{ items }, templates, ready] = await Promise.all([
    api.get('/api/campaigns'), api.get('/api/campaigns/templates'), api.get('/api/campaigns/ready')]);
  const audiences = Object.keys(templates).filter((a) => can(`${AREA[a]}.write`));
  const choices = audiences.flatMap((a) => templates[a].templates.map((t, i) => [`${a}:${i}`, `To ${a}: ${t.name}`]));
  const guide = audiences.length ? panel('Reach new people with AI', html`
      <ol class="steps">
        <li><b>Say who you want to reach.</b> AI searches the web and reads each company's own website.</li>
        <li><b>Choose the addresses.</b> Only addresses the companies publish themselves are shown.</li>
        <li><b>Read the emails.</b> AI writes one for each company. Change anything you like.</li>
        <li><b>Approve.</b> They go out from your Gmail, a few each working day. A reply stops the rest.</li>
      </ol>
      <div class="inline-actions">${audiences.map((a) => button('begin', `Find ${a}`, { audience: a }, 'primary'))}</div>
      ${readiness(ready, audiences)}`) : '';
  show(host, html`${nav('all')}${guide}${panel('Campaigns', table([
    ['Campaign', (c) => html`<a href="#/campaigns/${String(c.id)}">${c.name}</a><div class="muted">to ${c.audience}</div>`],
    ['State', (c) => pill(c.state)], ['People', (c) => String(c.people), 'num'],
    ['Written to', (c) => c.results && String(c.results.reached), 'num'],
    ['Replied', (c) => c.results && String(c.results.replied), 'num'],
    ['Interested', (c) => c.results && String(c.results.interested), 'num'],
    ['Bounced', (c) => c.results && String(c.results.bounced), 'num'],
    ['Started', (c) => c.started_at && dateTime(c.started_at)],
  ], items, 'No campaigns yet.'), choices.length ? button('add', 'New campaign') : '')}
    <p class="hint">New campaign writes to people already in the pipeline, from a ready-made text. An approver sees every message before the first
      one goes. A few go out each working day, and a reply stops the rest for that person.</p>`, {
    begin: async ({ audience }) => {
      const round_id = audience === 'investors' ? await chooseRound() : null;
      ask(`Find ${audience}`, [
        ...briefFields(audience, ready),
        { name: 'messages', label: 'Emails to each, if nobody answers', required: true, value: 3, whole: true,
          options: [[1, 'One'], [2, 'Two'], [3, 'Three']] },
        { name: 'sender_name', label: 'Signed by', required: true, value: app.me.full_name ?? app.me.name },
      ], async (v) => {
        const made = await api.post('/api/campaigns/with-ai', { ...briefOf(v), audience, round_id, messages: v.messages, sender_name: v.sender_name });
        window.location.hash = `#/campaigns/${made.id}`;
      }, 'Find them');
    },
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

const ABOUT = {
  customers: { topic: 'painting and coating tall structures by drone', ask: 'who looks after the painting of tall structures' },
  investors: { topic: 'AI-enabled drones for industrial painting', ask: 'whether a short introductory call makes sense' },
};

const briefFields = (audience, ready, brief = {}) => [
  { name: 'who', label: audience === 'investors' ? 'What kind of investor?' : 'What kind of company?', required: true, value: brief.who,
    ideas: ready.kinds[audience], hint: 'Choose one from the list or write your own, for example "cement plants with silos".' },
  { name: 'places', label: 'Where?', required: true, value: brief.places ?? 'India', hint: 'A city, state or country.' },
  { name: 'how_many', label: `How many, up to ${ready.most_companies}`, type: 'number', whole: true, required: true, value: brief.how_many ?? 10 },
  { name: 'topic', label: 'What are the emails about?', required: true, value: brief.topic ?? ABOUT[audience].topic },
  { name: 'ask', label: 'What do you want to ask them?', required: true, value: brief.ask ?? ABOUT[audience].ask },
  { name: 'websites', label: 'Websites you already know, one on each line', type: 'textarea', value: (brief.websites ?? []).join('\n') },
  { name: 'search', label: 'Let AI search the web for more', type: 'checkbox', value: brief.search ?? true },
];

const briefOf = (v) => ({
  who: v.who, places: v.places, how_many: v.how_many, topic: v.topic, ask: v.ask, search: v.search,
  websites: (v.websites ?? '').split(/[\s,]+/).filter(Boolean),
});

/** What is still missing before an email can really go out. */
function readiness(ready, audiences) {
  const missing = [
    !ready.ai && html`AI is not connected. ${ready.ai_missing}`,
    !ready.gmail && html`Gmail is not connected, so nothing can be sent yet. You can still find, write and approve.`,
    ...audiences.filter((a) => ready.modes[a] === 'draft_only').map((a) => html`Sending to ${a} is set to drafts only.
      <a href="#/campaigns/sending_mode">Change it</a>`),
  ].filter(Boolean);
  return missing.length ? html`<div class="banner warn"><b>Still to set up</b><ul>${missing.map((m) => html`<li>${m}</li>`)}</ul></div>`
    : html`<p class="hint">Ready: ${ready.ai_name} finds and writes, and emails go out from ${ready.sender}.</p>`;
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
  const [c, templates, ready] = await Promise.all([api.get(url), api.get('/api/campaigns/templates'), api.get('/api/campaigns/ready')]);
  const area = AREA[c.audience];
  const writer = can(`${area}.write`);
  const approver = mayApprove(area);
  const draft = c.state === 'draft' && !c.is_working;
  const problems = c.people.filter((p) => p.problem);
  const usesNote = c.steps.some((s) => `${s.subject} ${s.body}`.includes('{{note}}'));
  const act = async (path, body, done) => {
    await api.post(`${url}/${path}`, body);
    if (done) toast(done);
    reload();
  };
  const why = (title, path) => ask(title, [{ name: 'reason', label: 'Reason', required: true }], (v) => act(path, v));

  const steps = html`<div class="inline-actions">
    ${writer && draft ? html`${button('edit', 'Edit')}${c.brief ? '' : button('enrol', 'Add people by itself')}` : ''}
    ${writer && c.state === 'pending_approval' ? html`${button('reopen', 'Change it')}${button('start', 'Start', {}, 'small primary')}` : ''}
    ${writer && c.state === 'active' ? button('pause', 'Pause') : ''}
    ${approver && c.state === 'paused' ? button('resume', 'Resume', {}, 'small primary') : ''}
    ${writer && !['finished', 'cancelled'].includes(c.state) ? button('cancel', 'Cancel campaign') : ''}</div>`;

  const r = c.results;
  show(host, html`${nav('all')}${stepBar(c)}${progress(c, writer)}
    ${c.paused_reason && c.state === 'paused' ? html`<div class="banner warn">Paused: ${c.paused_reason}</div>` : ''}
    ${panel(html`${c.name} ${pill(c.state)}`, html`${facts([
      ['To', c.audience], ['Signed by', c.sender_name], ['Most new messages a day', String(c.daily_limit)],
      ['Looking for', c.brief && `${c.brief.who}, ${c.brief.places}`], ['About', c.brief?.topic], ['Made by', c.created_by], ['Approved by', c.approved_by],
      ['If nobody answers', c.then_nurture ? 'Move them to nurture a week after the last message' : 'Leave them where they are'],
      ['Adds people by itself', c.auto_enrol ? enrolment(c) : !c.brief && 'No'], ['Started', c.started_at && dateTime(c.started_at)],
    ])}${c.state === 'pending_approval' ? html`<p class="muted">An approver decides in their Inbox. Then press Start.</p>` : ''}`, steps)}
    ${c.started_at ? panel('Results', html`<div class="grid cols-3">${[
      ['Written to', r.reached, `${r.sent} messages in all`], ['Replied', r.replied, `${r.interested} interested`],
      ['Bounced', r.bounced, `${r.opted_out} opted out`],
    ].map(([label, value, sub]) => html`<div class="metric"><div class="label">${label}</div>
      <div class="value">${String(value)}</div><div class="sub">${sub}</div></div>`)}</div>${outcomes(c, r)}`) : ''}
    ${companies(c, ready, writer && draft)}
    ${c.brief ? '' : panel('Messages', standardText(c, draft, templates))}
    ${panel(`People (${c.people.length})`, html`
      ${draft && problems.length ? html`<p class="error">${problems.length} cannot be written to as things stand. Fix the record or remove them.</p>` : ''}
      ${c.people.length ? c.people.map((p) => html`<div class="company"><div class="panel-head"><h3>${p.name}
          <span class="muted">${p.organisation} · ${p.email}</span></h3><div>${p.is_automatic ? pill('added by itself') : ''} ${pill(p.state)}</div></div>
        ${p.stopped_reason ? html`<p class="muted">${p.stopped_reason}</p>` : ''}
        ${p.problem ? html`<p class="error">${p.problem}</p>` : ''}
        ${p.own_text_problem ? html`<p class="error">${p.own_text_problem}. The standard text is shown instead.</p>` : ''}
        ${p.own_text_by ? html`<p class="hint">${p.own_text_by === 'ai' ? 'Written by AI from their website' : `Written by ${p.own_text_by}`}</p>` : ''}
        ${p.messages.map((m) => html`<details ${raw(c.brief && draft && m.position === 1 ? 'open' : '')}>
          <summary>${m.subject} ${m.position > 1 && m.wait_days ? html`<span class="muted">after ${m.wait_days} days without an answer</span>` : ''}
            ${m.state ? pill(m.state) : ''}</summary><pre class="output email">${m.body}</pre></details>
          ${m.dispatch && unsettled(m) ? button('settle', 'Did it go out?', { id: m.id }) : ''}`)}
        ${writer && draft ? html`<div class="inline-actions">${button('text', 'Change text', { id: p.id })}
          ${ready.ai ? button('rewrite', p.own_text ? 'Write again' : 'Write with AI', { id: p.id }) : ''}
          ${usesNote ? html`${button('note', p.note ? 'Edit note' : 'Add note', { id: p.id })}${button('suggest', 'Suggest', { id: p.id })}` : ''}
          ${ready.gmail ? button('test', 'Send me a test', { id: p.id }) : ''}${button('remove', 'Remove', { id: p.id })}</div>` : ''}</div>`)
        : html`<p class="empty">${c.brief ? 'Nobody yet. Choose addresses above first.' : 'Nobody yet.'}</p>`}
      ${c.brief ? html`<details><summary>Standard text, used where AI could not write</summary>${standardText(c, draft, templates)}</details>` : ''}`,
      writer && draft ? html`<div class="inline-actions">${button('choose', 'Add people')}
        ${ready.ai && c.people.some((p) => !p.own_text) ? button('write', 'Write all with AI', {}, c.brief ? 'primary' : 'small') : ''}</div>` : '')}
    ${writer && draft && c.people.length ? approval(c, ready, problems) : ''}`, {
    stop: () => act('stop-work', undefined, 'Stopping'),
    find: () => ask(c.companies.length ? 'Find more companies' : 'Find companies with AI', briefFields(c.audience, ready, c.brief ?? {}),
      (v) => act('find', briefOf(v)), 'Find them'),
    leave: async ({ id: pid }) => {
      await api.del(`${url}/companies/${pid}`);
      reload();
    },
    use: () => useAddresses(c, host, act),
    write: () => act('write'),
    text: ({ id: pid }) => editText(c.people.find((p) => p.id === pid), url),
    rewrite: ({ id: pid }) => ask('Write these emails again', [
      { name: 'instruction', label: 'What should change?', type: 'textarea', hint: 'For example: shorter, or mention their storage tanks. Leave empty for a fresh try.' },
    ], async (v) => act(`people/${pid}/rewrite`, { instruction: v.instruction ?? '' }), 'Write'),
    test: async ({ id: pid }) => {
      const { sent_to: to } = await api.post(`${url}/test`, { recipient_id: pid });
      toast(`Sent to ${to} only`);
    },
    golive: () => ask('Approve and start sending', [
      { name: 'read', label: `I have read all ${c.people.length === 1 ? 'the emails' : `emails to ${c.people.length} people`} and approve them as shown`, type: 'checkbox' },
    ], async (v) => {
      if (!v.read) throw new Error('Tick the box once you have read them');
      await act('approve-and-start', { seen: c.seen }, 'Started. Emails go out in working hours.');
    }, 'Approve and start'),
    alone: () => ask('Approve your own campaigns', [
      { name: 'sure', label: 'One person may both write and approve a campaign. You can change this back in Admin, under Approvals.', type: 'checkbox' },
    ], async (v) => {
      if (!v.sure) throw new Error('Tick the box to allow it');
      await api.put('/api/admin/policies', { action: 'campaign.start', min_amount: '0', approvals_required: 1, allow_self_approval: true });
      reload();
    }, 'Allow it'),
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
  if (c.is_working) follow(host, url);
}

const standardText = (c, draft, templates) => html`${c.steps.map((s) => html`<h3>${s.position === 1 ? 'First' : `Then after ${s.wait_days} days`}${s.subject ? `: ${s.subject}` : ''}</h3>
      <pre class="output">${s.body}</pre>`)}${draft ? fieldHelp(templates[c.audience].fields) : ''}`;

/** Where the campaign stands, in one line. */
function stepBar(c) {
  const at = ['active', 'paused', 'finished'].includes(c.state) ? 4 : c.state === 'pending_approval' ? 3
    : !c.people.length ? (c.companies.length && !c.is_working ? 1 : 0) : 2;
  if (c.state === 'cancelled' || !c.brief) return '';
  return html`<ol class="stepbar">${['Find companies', 'Choose addresses', 'Read the emails', 'Approve', 'Sending'].map((name, i) => html`<li
    class="${i < at ? 'done' : i === at ? 'now' : ''}" ${raw(i === at ? 'aria-current="step"' : '')}>${name}</li>`)}</ol>`;
}

const counted = (w) => (w.total ? `${w.step} (${w.done} of ${w.total})` : w.step);

const noteList = (w) => (w.notes?.length ? html`<details><summary>${w.notes.length} left out or not written, and why</summary>
  <ul>${w.notes.map((n) => html`<li>${n}</li>`)}</ul></details>` : '');

function progress(c, writer) {
  const w = c.work;
  if (!w) return '';
  if (!c.is_working) {
    const stuck = ['queued', 'running', 'stopping'].includes(w.state);
    const bad = stuck || w.state === 'failed';
    if (!bad && !w.notes?.length && !w.step.startsWith('Stopped')) return '';
    return html`<div class="banner ${bad ? 'bad' : 'info'}">${stuck ? 'The work stopped without finishing. Press it again; what was done is kept.' : w.step}${noteList(w)}</div>`;
  }
  return html`<div class="banner info working" role="status"><b>${w.kind === 'find' ? 'AI is finding companies' : 'AI is writing the emails'}</b>
    <div data-step>${counted(w)}</div><progress max="${String(w.total || 1)}" value="${String(w.done)}"></progress>
    <p>You can leave this page; the work goes on.</p>${writer ? button('stop', 'Stop') : ''}</div>`;
}

/** Ask how far the work is, and show the page again when it is done. */
function follow(host, url) {
  const box = host.querySelector('.working');
  let failures = 0;
  const look = async () => {
    if (!box.isConnected) return;
    try {
      const { work, is_working: working } = await api.get(`${url}/work`);
      if (!box.isConnected) return;
      if (!working) {
        reload();
        return;
      }
      box.querySelector('[data-step]').textContent = counted(work);
      const bar = box.querySelector('progress');
      bar.max = work.total || 1;
      bar.value = work.done;
      failures = 0;
    } catch {
      failures += 1;
    }
    if (failures < 20) setTimeout(look, 3000);
  };
  setTimeout(look, 2000);
}

/** Each company, what its own website says, and the addresses it publishes. */
function companies(c, ready, may) {
  if (!c.companies.length && !may) return '';
  const finder = may && ready.ai ? button('find', c.companies.length ? 'Find more' : 'Find companies with AI', {}, c.brief && !c.companies.length ? 'primary' : 'small') : '';
  const page = AREA[c.audience] === 'sales' ? (x) => `#/sales/accounts/${x.account_id}` : (x) => `#/fundraising/investors/${x.firm_id}`;
  const box = (x, a) => html`<label class="check"><input type="checkbox" name="address" value="${JSON.stringify([x.id, a.address])}"
      data-shared="${String(a.shared)}" ${raw(a.added ? 'checked disabled' : a.suggested ? 'checked' : '')} ${raw(may ? '' : 'disabled')}>
      <span>${a.address} ${a.added ? pill('added') : a.shared ? '' : pill('one person')}
      <a href="${a.page_url}" target="_blank" rel="noopener noreferrer" title="${a.context}">where it is published</a></span></label>`;
  const open = c.companies.some((x) => x.addresses.some((a) => !a.added));
  // Once people are chosen their emails matter; the companies stay one click away.
  const fold = (list) => (c.people.length ? html`<details><summary>Show the companies and their other addresses</summary>${list}</details>` : list);
  return panel(`Companies (${c.companies.length})`, c.companies.length ? fold(html`
    ${c.companies.map((x) => html`<div class="company"><div class="panel-head"><h3><a href="${page(x)}">${x.name}</a>
        <span class="muted">${x.website}</span></h3>${may && !x.addresses.some((a) => a.added) ? button('leave', 'Leave out', { id: x.id }) : ''}</div>
      ${x.doubt ? html`<p class="error">May not fit: ${x.doubt}</p>` : ''}
      ${x.facts.map((f) => html`<blockquote>${f.quote} <a href="${f.url}" target="_blank" rel="noopener noreferrer">source</a></blockquote>`)}
      ${x.addresses.length ? x.addresses.map((a) => box(x, a)) : html`<p class="muted">No email address is published on their website.</p>`}</div>`)}
    ${may && open ? html`<div class="inline-actions">${button('use', 'Use the ticked addresses', {}, 'primary')}</div>
      <p class="hint">Only addresses found on the company's own website are listed. Nothing is guessed.</p>` : ''}`)
    : html`<p class="empty">${c.brief ? 'No companies found yet.' : 'Let AI find companies, or add people you already have below.'}</p>`, finder);
}

function useAddresses(c, host, act) {
  const ticked = [...host.querySelectorAll('[name="address"]:checked:not(:disabled)')].map((n) => {
    const [prospect_id, address] = JSON.parse(n.value);
    return { prospect_id, address, shared: n.dataset.shared === 'true' };
  });
  if (!ticked.length) throw new Error('Tick at least one address');
  const personal = ticked.filter((t) => !t.shared);
  ask(ticked.length === 1 ? 'Use this address' : `Use these ${ticked.length} addresses`, [
    ...personal.flatMap((t, i) => [{ name: `name_${i}`, label: `Whose address is ${t.address}?`, required: true,
      hint: 'Their name as the website gives it. It is used in the greeting.' }]),
    { name: 'confirmed', label: 'I checked that these addresses are published for business enquiries', type: 'checkbox' },
  ], async (v) => {
    if (!v.confirmed) throw new Error('Tick the box once you have checked');
    const chosen = ticked.map(({ prospect_id, address }) => {
      const i = personal.findIndex((t) => t.address === address && t.prospect_id === prospect_id);
      return { prospect_id, address, full_name: i < 0 ? null : v[`name_${i}`] };
    });
    const done = await api.post(`/api/campaigns/${c.id}/addresses`, { chosen, confirmed: true });
    if (done.problems.length) toast(done.problems.join(' '), 'bad');
    reload();
  }, 'Use them');
}

/** The words of one person's emails. The greeting and signature stay the platform's. */
function editText(p, url) {
  if (!p.messages.length) throw new Error(p.problem ?? 'There is no text to change yet');
  ask(`Emails to ${p.name}`, [
    ...p.messages.flatMap((m, i) => [
      { name: `subject_${i}`, label: `Email ${i + 1}: subject`, required: i === 0, value: i && m.subject.startsWith('Re: ') ? '' : m.subject,
        hint: i ? 'Leave empty to continue the same conversation.' : '' },
      { name: `body_${i}`, label: `Email ${i + 1}: text`, type: 'textarea', required: true, value: m.text,
        hint: i ? '' : 'The greeting, your name and how to opt out are added for you.' },
    ]),
    ...(p.own_text ? [{ name: 'standard', label: 'Forget this and use the standard text', type: 'checkbox' }] : []),
  ], async (v) => {
    const messages = v.standard ? [] : p.messages.map((_, i) => ({ subject: v[`subject_${i}`] ?? null, body: v[`body_${i}`] }));
    await api.put(`${url}/people/${p.id}/text`, { messages });
    reload();
  });
}

function approval(c, ready, problems) {
  const emails = c.people.reduce((n, p) => n + p.messages.length, 0);
  const days = Math.ceil(c.people.length / c.daily_limit);
  return panel('Approve and send', html`<p>Up to ${emails} emails to ${c.people.length} ${c.people.length === 1 ? 'person' : 'people'},
      at most ${c.daily_limit} new ones a day, so the first emails take about ${days} working ${days === 1 ? 'day' : 'days'}.
      Whoever answers, opts out or bounces gets nothing more.</p>
    ${readiness(ready, [c.audience])}
    ${problems.length ? html`<p class="error">Fix or remove the ${problems.length} above who cannot be written to first.</p>` : ''}
    <div class="inline-actions">${c.approves_alone ? button('golive', 'Approve and start', {}, 'primary') : ''}
      ${button('submit', 'Request approval', {}, c.approves_alone ? 'small' : 'primary')}
      ${!c.approves_alone && ready.may_change_rule ? button('alone', 'I work alone: let me approve my own') : ''}</div>`);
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
