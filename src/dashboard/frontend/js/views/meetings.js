/* Meetings with investors and customers: arranging, preparing, recording. */

import { api, dateTime } from '../api.js';
import { state as app, toast } from '../app.js';
import { ask, button, can, facts, html, panel, people, pill, reload, show, table, words } from '../ui.js';

const M = '/api/meetings';
const utc = (local) => new Date(local).toISOString();
/** A stored UTC moment, as the value of a datetime-local field. */
const local = (stored) => {
  const at = new Date(`${stored}Z`);
  return new Date(at.getTime() - at.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
};
const about = (m) => (m.opportunity_id ? `sales/opportunities/${m.opportunity_id}` : m.lead_id ? `sales/leads/${m.lead_id}`
  : m.target_id ? `fundraising/targets/${m.target_id}` : null);

export const meetingFields = (v = {}) => [
  { name: 'title', label: 'Title', required: true, value: v.title },
  { name: 'starts_at', label: 'Starts, in your own time', type: 'datetime-local', required: true, value: v.starts_at && local(v.starts_at) },
  { name: 'ends_at', label: 'Ends', type: 'datetime-local', required: true, value: v.ends_at && local(v.ends_at) },
  { name: 'location', label: 'Place or link', value: v.location },
  { name: 'agenda', label: 'Agenda', type: 'textarea', value: v.agenda, hint: 'Anyone you invite sees this.' },
];

/** Record an agreed meeting. `whom` is {target_id}, {lead_id} or {opportunity_id}. */
export const addMeeting = (whom, title) => ask('Add an agreed meeting', meetingFields({ title }), async (v) => {
  const made = await api.post(M, { ...v, ...whom, starts_at: utc(v.starts_at), ends_at: utc(v.ends_at) });
  window.location.hash = `#/meetings/${made.id}`;
});

export async function renderMeetings(host, [id] = []) {
  if (Number(id)) await renderMeeting(host, id);
  else await renderList(host, id === 'all');
}

async function renderList(host, everything) {
  const { items } = await api.get(M, { everything });
  const now = new Date().toISOString();
  const done = (m) => m.outcome_note || m.status === 'cancelled';
  const groups = [
    ['Coming up', items.filter((m) => !done(m) && m.starts_at >= now).reverse()],
    ['Outcome not recorded', items.filter((m) => !done(m) && m.starts_at < now)],
    ...(everything ? [['Finished', items.filter(done)]] : []),
  ];
  const mayFind = can('sales.write') || can('fundraising.write');
  show(host, html`<h1>Meetings</h1>
    ${groups.map(([title, rows]) => panel(title, table([
      ['When', (m) => `${dateTime(m.starts_at)} UTC`],
      ['Meeting', (m) => html`<a href="#/meetings/${String(m.id)}">${m.title}</a><div class="muted">${words(m.area)} ${m.location ?? ''}</div>`],
      ['Calendar', (m) => (m.external_calendar_id ? pill('in calendar') : '')], ['Invited', (m) => (m.invited ?? []).join(', ')],
      ['Outcome', (m) => m.outcome_note],
    ], rows, 'None.')))}
    <div class="inline-actions">${mayFind ? button('free', 'Find free times') : ''}
      <a href="#/meetings${everything ? '' : '/all'}">${everything ? 'Hide finished meetings' : 'Show finished meetings'}</a></div>
    <p class="hint">Add a meeting from an investor's, lead's or opportunity's page. Nothing goes into a calendar, and nobody is invited, until you choose that on the meeting's page.</p>`, {
    free: () => ask('Find free times', [
      { name: 'day', label: 'From', type: 'date', required: true, value: now.slice(0, 10) },
      { name: 'minutes', label: 'Length in minutes', required: true, whole: true, value: 30, options: [30, 45, 60, 90] },
    ], async (v) => {
      const found = await api.get(`${M}/free-times`, v);
      ask('Free times', [{ name: 'times', label: 'Working hours, next five days, UTC', type: 'textarea',
        value: found.items.map((t) => `${dateTime(t.starts_at)} to ${t.ends_at.slice(11, 16)}`).join('\n') || 'None.' }], async () => {}, 'Close');
    }, 'Find'),
  });
}

const bullets = (rows, empty) => (rows?.length ? html`<ul>${rows.map((r) => html`<li>${r}</li>`)}</ul>` : html`<p class="empty">${empty}</p>`);

async function renderMeeting(host, id) {
  const url = `${M}/${id}`;
  const m = await api.get(url);
  const s = m.sheet;
  const writer = can(`${m.area}.write`);
  const open = !m.outcome_note && m.status !== 'cancelled';
  const page = about(m);
  const save = async (method, path, body, done) => {
    await api[method](path, body);
    if (done) toast(done);
    reload();
  };
  show(host, html`<h1>${m.title}</h1>
    ${panel(html`${pill(m.status)} ${s.stage ? pill(s.stage) : ''}`, facts([
      ['With', page ? html`<a href="#/${page}">${s.about ?? 'their page'}</a>` : s.about],
      ['When', `${dateTime(m.starts_at)} to ${m.ends_at.slice(11, 16)} UTC`], ['Where', m.location], ['Agenda', m.agenda],
      ['Calendar', m.external_calendar_id && (m.calendar_link ? html`<a href="${m.calendar_link}" target="_blank" rel="noopener noreferrer">Google Calendar</a>` : 'In Google Calendar')],
      ['Invited', (m.invited ?? []).join(', ')], ['Notes', m.notes], ['Outcome', m.outcome_note], ['Agreed actions', (m.action_items ?? []).join('; ')],
      ['Presentation', s.deck && `${s.deck.title} (${s.deck.filename}, version ${s.deck.version})`],
    ]), writer ? html`<div class="inline-actions">${button('edit', open ? 'Edit' : 'Edit notes')}
      ${m.area === 'fundraising' ? button('deck', 'Choose presentation') : ''}
      ${open ? html`${button('calendar', m.external_calendar_id ? 'Update calendar' : 'Put in my calendar')}
        ${can(`${m.area}.approve`) ? button('invite', 'Invite people') : ''}${button('outcome', 'Record outcome', {}, 'small primary')}` : ''}</div>` : '')}
    <div class="grid cols-2">
      ${panel('Who', bullets(s.who, 'Nobody is recorded yet.'))}${panel('What we know', bullets(s.known, 'Nothing is recorded yet.'))}
      ${panel('Ask them', bullets(s.ask, 'The usual questions are answered.'))}${panel('Still open', bullets(s.open, 'Nothing.'))}
      ${panel('What we can say, because it is verified', bullets(s.we_can_say, 'No verified statements yet. Verify facts in the company profile.'))}
      ${panel('Do not present as fact', bullets(s.do_not_claim, 'Nothing.'))}</div>
    ${panel('The conversation so far', bullets(s.said, 'Nothing yet.'))}`, {
    edit: () => ask('Edit meeting', [...(open ? meetingFields(m) : []),
      { name: 'notes', label: 'Notes, seen only by us', type: 'textarea', value: m.notes, clear: true }],
    (v) => save('patch', url, open ? { ...v, starts_at: utc(v.starts_at), ends_at: utc(v.ends_at) } : v)),
    deck: async () => {
      const files = (await api.get('/api/fundraising/files')).items.filter((f) => f.access === 'investors' && !f.withdrawn_at);
      if (!files.length) throw new Error('No file is cleared for investors yet. Clear one in the data room first.');
      ask('Choose presentation', [{ name: 'deck_file_id', label: 'File', required: true, whole: true, options: files.map((f) => [f.id, f.title]) }],
        (v) => save('patch', url, v));
    },
    calendar: () => save('post', `${url}/calendar`, {}, 'In your Google Calendar'),
    invite: async () => {
      const options = m.area === 'fundraising'
        ? (await api.get(`/api/fundraising/targets/${m.target_id}`)).people.filter((p) => p.work_email).map((p) => [p.id, `${p.full_name}, ${p.work_email}`])
        : (await api.get(`/api/sales/accounts/${m.account_id}`)).contacts.filter((c) => c.email).map((c) => [c.id, `${c.full_name}, ${c.email}`]);
      ask('Invite people by email', [{ name: 'invite', label: 'Google sends each of these an invitation now', type: 'checks', options }], async (v) => {
        if (!v.invite.length) throw new Error('Choose at least one person');
        await save('post', `${url}/calendar`, v, 'Invited');
      }, 'Send invitations');
    },
    outcome: async () => {
      const owners = await people();
      // What the notes promise is filled in. Whoever records it decides what stays.
      const said = m.notes ? (await api.get(`${url}/promises`)).items : [];
      const rows = Array.from({ length: Math.min(12, Math.max(3, said.length + 1)) }, (_, n) => n + 1);
      ask('What came of it?', [
        { name: 'held', label: 'Did it take place?', required: true, options: [['yes', 'Yes'], ['no', 'No']] },
        { name: 'outcome', label: 'What was said, or why not', type: 'textarea', required: true },
        ...rows.flatMap((n) => [
          { name: `what_${n}`, label: `Agreed action ${n}`, value: said[n - 1]?.what, hint: said[n - 1] && `From the notes: “${said[n - 1].from}”` },
          { name: `owner_${n}`, label: 'Who does it', whole: true, options: owners, value: said[n - 1]?.owner_id ?? app.me.user_id },
          { name: `due_${n}`, label: 'By', type: 'date', value: said[n - 1]?.due_on }]),
      ], (v) => save('post', `${url}/outcome`, {
        held: v.held === 'yes', outcome: v.outcome,
        actions: rows.filter((n) => v[`what_${n}`]).map((n) => ({ what: v[`what_${n}`], owner_id: v[`owner_${n}`] ?? null, due_on: v[`due_${n}`] ?? null })),
      }));
    },
  });
}
