/* What the sales and fundraising screens share: messages, imports and sources. */

import { api, dateTime } from './api.js';
import { toast } from './app.js';
import { ask, button, can, html, panel, pill, reload, words } from './ui.js';

const CONFIDENCE = ['unverified', 'low', 'medium', 'high'];

/** Where a fact came from. Asked for everything recorded about someone else. */
export const sourceFields = (v = {}) => [
  { name: 'source_url', label: 'Source link', type: 'url', value: v.source_url },
  { name: 'evidence', label: 'What the source says', type: 'textarea', value: v.evidence, hint: 'A link or a note is needed: how do we know this?' },
  { name: 'last_verified_on', label: 'Last checked', type: 'date', value: v.last_verified_on },
  { name: 'confidence', label: 'Confidence', options: CONFIDENCE, required: true, value: v.confidence ?? 'unverified' },
];

const BASES = [
  ['none', 'None recorded (cannot be written to)'],
  ['published_business_contact', 'Published business contact'],
  ['consent', 'Consent'],
  ['existing_relationship', 'Existing relationship'],
];

export const basisFields = (v = {}) => [
  { name: 'lawful_basis', label: 'Basis for writing to them', required: true, value: v.lawful_basis ?? 'none', options: BASES },
  { name: 'lawful_basis_note', label: 'How the basis arose', type: 'textarea', value: v.lawful_basis_note },
];

export const EMAIL_HINT = 'Only an address you have been given or found published. Never a guess.';

/** The same fields for editing: an emptied optional one is cleared. */
export const clearable = (fields) => fields.map((f) => ({ ...f, clear: !f.required }));

export const replyFields = (name, options) => [
  { name: 'text', label: 'Paste the reply', type: 'textarea', required: true },
  { name, label: 'About', options, whole: true },
  { name: 'reply_class', label: 'Meaning', hint: 'Leave empty to work it out from the text.', options: ['positive', 'question', 'not_now', 'negative', 'unsubscribe', 'out_of_office', 'bounce', 'wrong_person', 'unclear'] },
];

export const timeline = (entries) => (entries.length
  ? html`<ul class="plain">${entries.map((x) => html`<li>
      <span class="muted">${dateTime(x.occurred_at)} · ${words(x.kind)} · ${x.actor}</span>
      ${pill(x.reply_class)}<div class="pre">${x.summary}</div></li>`)}</ul>`
  : html`<p class="empty">Nothing yet.</p>`);

/* -- messages ---------------------------------------------------------------- */

/** Whether a person has to say if a message went out. */
export const unsettled = (m) => m.dispatch === 'ambiguous' || (m.in_drafts && m.dispatch === 'reserved');

const state = (m) => {
  if (m.dispatch === 'ambiguous') return 'sending unclear';
  if (m.in_drafts && m.dispatch === 'reserved') return 'in Gmail drafts';
  return m.state === 'reserved' ? 'queued' : m.state;
};

export const settle = (base, id) => ask('Did it go out?', [
  { name: 'sent', label: 'Answer', required: true, options: [['yes', 'Yes, it was sent'], ['no', 'No, it was not sent']] },
  { name: 'note', label: 'How do you know?', required: true, hint: "Look in Gmail's Sent folder." },
], async (v) => {
  await api.post(`${base}/messages/${id}/settle`, { ...v, sent: v.sent === 'yes' });
  reload();
});

/** The messages under `base`, and the actions for their buttons. */
export function messageList(items, base, approver, empty) {
  const act = (path, done) => async ({ id }) => {
    await api.post(`${base}/messages/${id}/${path}`);
    toast(done);
    reload();
  };
  const single = (m) => !m.campaign_recipient_id;
  const markup = items.length ? items.map((m) => panel(html`${m.subject} ${pill(state(m))}`, html`
      <p class="muted">To ${m.recipient_address}, message ${String(m.sequence_step)}</p>
      ${m.problem ? html`<p class="error">${m.problem}</p>` : ''}<pre class="output">${m.body_text}</pre>`,
  html`<div class="inline-actions">
      ${single(m) ? '' : html`<span class="muted">Part of a campaign</span>`}
      ${single(m) && ['draft', 'approved'].includes(m.state) ? button('edit', 'Edit', { id: m.id }) : ''}
      ${single(m) && m.state === 'draft' && approver ? button('approve', 'Approve', { id: m.id }, 'small primary') : ''}
      ${single(m) && m.state === 'approved' && approver ? html`${button('queue', 'Queue to send', { id: m.id }, 'small primary')}
        ${button('toDrafts', 'Put in Gmail drafts', { id: m.id })}` : ''}
      ${unsettled(m) ? button('settle', 'Did it go out?', { id: m.id }) : ''}</div>`)) : html`<p class="empty">${empty}</p>`;
  return {
    markup: html`<p class="muted">Nothing is sent until an approver approves the exact text and queues it.
      Editing withdraws the approval.</p>${markup}`,
    actions: {
      edit: ({ id }) => {
        const m = items.find((x) => x.id === id);
        ask('Edit message', [
          { name: 'subject', label: 'Subject', required: true, value: m.subject },
          { name: 'body_text', label: 'Text', type: 'textarea', required: true, value: m.body_text },
        ], async (v) => {
          await api.patch(`${base}/messages/${id}`, v);
          reload();
        });
      },
      approve: act('approve', 'Approved'),
      queue: act('reserve-send', 'Queued'),
      toDrafts: act('gmail-draft', 'In your Gmail drafts. Send it from there, then say so here.'),
      settle: ({ id }) => settle(base, id),
    },
  };
}

/* -- importing a list ---------------------------------------------------------- */

/** Choose a CSV, show what would happen, and add it if the person agrees. */
export function importCsv(path, extra, describe, after = reload) {
  const picker = document.createElement('input');
  picker.type = 'file';
  picker.accept = '.csv,text/csv';
  picker.addEventListener('change', async () => {
    try {
      const file = picker.files[0];
      const body = { ...extra, filename: file.name, content: await file.text() };
      const preview = await api.post(path, body);
      const problems = preview.rows.filter((r) => r.problem)
        .map((r) => `Row ${r.row} ${r.name ?? ''}: ${r.problem}`);
      const ignored = preview.ignored_columns.length ? `Columns ignored: ${preview.ignored_columns.join(', ')}\n` : '';
      ask(`Import ${file.name}`, [{
        name: 'report', label: `${preview.valid} of ${preview.rows.length} rows can be added`,
        type: 'textarea', value: ignored + (problems.join('\n') || 'No problems found.'),
      }], async () => {
        const done = await api.post(path, { ...body, commit: true });
        toast(describe(done));
        await after(done);
      }, `Add ${preview.valid}`);
    } catch (error) {
      toast(error.message, 'bad');
    }
  });
  picker.click();
}

export const mayApprove = (area) => can(`${area}.approve`);
