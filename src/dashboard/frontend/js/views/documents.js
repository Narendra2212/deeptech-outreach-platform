/* Company documents: contracts, NDAs, IP and company papers, with versions, readers and dates. */

import { api, dateTime } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, people, pill, reload, show, table, words } from '../ui.js';
import { said } from './projects.js';

const D = '/api/documents';
const KINDS = ['contract', 'nda', 'intellectual_property', 'company_paper', 'employment', 'insurance', 'licence', 'policy', 'other'];
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const kindName = (k) => (k === 'nda' ? 'NDA' : words(k).replace(/^./, (c) => c.toUpperCase()));

export async function renderDocuments(host, [first, id] = []) {
  if (Number(first)) await renderDocument(host, first);
  else await renderList(host, first === 'kind' && KINDS.includes(id) ? id : null);
}

const fields = (v, owners, projects) => [
  { name: 'title', label: 'Title', required: true, value: v.title },
  { name: 'kind', label: 'Kind', required: true, value: v.kind, options: KINDS.map((k) => [k, kindName(k)]) },
  { name: 'access', label: 'Who may see it', required: true, value: v.access ?? 'confidential',
    options: [['confidential', 'Only its owner, the people named on it and founders'], ['company', 'Everyone who may read company documents']] },
  { name: 'party', label: 'Other party, or the office that issued it', value: v.party, clear: true },
  { name: 'reference', label: 'Their number for it', value: v.reference, clear: true, hint: 'Such as a contract number or patent application number.' },
  { name: 'summary', label: 'What a reader needs to know', type: 'textarea', value: v.summary, clear: true },
  { name: 'owner_id', label: 'Looked after by', whole: true, value: v.owner_id, options: owners, hint: 'Gets the reminders.' },
  ...(projects.length ? [{ name: 'project_id', label: 'Project', whole: true, value: v.project_id, clear: true, options: projects }] : []),
  { name: 'starts_on', label: 'Applies from', type: 'date', value: v.starts_on, clear: true },
  { name: 'expires_on', label: 'Runs out, renews or needs a fee on', type: 'date', value: v.expires_on, clear: true },
  { name: 'notice_by', label: 'Last day to cancel or renew', type: 'date', value: v.notice_by, clear: true },
  { name: 'renews_itself', label: 'Renews itself unless cancelled', type: 'checkbox', value: v.renews_itself },
  { name: 'remind_days', label: 'Remind this many days before', type: 'number', whole: true, required: true, value: v.remind_days ?? 30 },
];
const projectOptions = async () => (can('projects.read') ? (await api.get('/api/projects')).items.map((p) => [p.id, p.name]) : []);

const coming = (d) => d.dates.map((x) => html`<div>${x.on} <span class="muted">${x.what.toLowerCase()}</span> ${x.passed ? pill('overdue') : x.near ? pill('due soon') : ''}</div>`);

async function renderList(host, kind) {
  const [{ items, total }, owners, projects] = await Promise.all([api.get(D, kind ? { kind } : {}), people(), projectOptions()]);
  const names = Object.fromEntries(owners);
  show(host, html`<h1>Company documents</h1>
    <nav class="subtabs"><a href="#/documents" class="${kind ? '' : 'active'}">All</a>${KINDS.map((k) => html`<a href="#/documents/kind/${k}" class="${k === kind ? 'active' : ''}">${kindName(k)}</a>`)}</nav>
    <p class="muted">Only documents you may see are listed. Every version is kept, and every opening is recorded. Nothing here reaches investors by itself.</p>
    ${panel(`Documents (${total})`, table([
      ['Document', (d) => html`<a href="#/documents/${String(d.id)}">${d.title}</a><div class="muted">${d.party}</div>`], ['Kind', (d) => kindName(d.kind)],
      ['State', (d) => pill(d.state)], ['Seen by', (d) => pill(d.access)], ['Dates', coming], ['Looked after by', (d) => names[d.owner_id]],
    ], items, 'No documents here.'), can('documents.write') ? button('add', 'Add document', {}, 'primary') : '')}`, {
    add: () => ask('Add document', [
      ...fields({ kind }, owners, projects),
      { name: 'in_force', label: 'Already signed or issued', type: 'checkbox', hint: 'Leave empty for a draft. A draft needs a founder\'s approval before it is signed.' },
      { name: 'signed_on', label: 'Signed on', type: 'date' }, { name: 'file', label: 'File, up to 15 MB', type: 'file' },
    ], async ({ file, ...v }) => {
      const made = await api.post(D, v);
      window.location.hash = `#/documents/${made.id}`;
      if (file) await api.upload(`${D}/${made.id}/versions`, file, { filename: file.name, note: 'First version' }).then(reload, (error) => toast(error.message, 'bad'));
    }, 'Add'),
  });
}

async function renderDocument(host, id) {
  const url = `${D}/${id}`;
  const [d, owners, projects] = await Promise.all([api.get(url), people(), projectOptions()]);
  const history = d.can_manage ? (await api.get(`${url}/history`)).items : [];
  const live = d.can_change && d.state !== 'ended';
  const approved = d.approval?.state === 'approved';
  const asked = d.approval?.state === 'pending';
  const founder = can('documents.approve');
  const send = async (method, path, body, done) => { await api[method](`${url}${path}`, body); if (done) toast(done); reload(); };
  show(host, html`<h1>Company documents</h1><nav class="subtabs"><a href="#/documents">All documents</a></nav>
    ${panel(html`${d.title} ${pill(d.state)} ${pill(d.access)}`, html`${facts([
      ['Kind', kindName(d.kind)], ['Other party or office', d.party], ['Their number', d.reference], ['Looked after by', d.owner],
      ['Project', d.project_id && html`<a href="#/projects/${String(d.project_id)}">${Object.fromEntries(projects)[d.project_id] ?? 'Open'}</a>`],
      ['Signed on', d.signed_on], ['Applies from', d.starts_on], ['Dates', d.dates.length > 0 && coming(d)], ['Reminder', d.dates.length > 0 && `${d.remind_days} days before`],
      ['What to know', d.summary], ['Ended because', d.ended_reason],
    ])}${d.state === 'draft' ? html`${said(d.approval)}${asked ? html`<p class="muted">A founder is asked to agree to version ${d.latest}. A change means asking again.</p>` : ''}
      ${approved ? html`<p>Approved. Have it signed, then file the signed copy here.</p>` : ''}` : ''}`,
    live ? html`<div class="inline-actions">${button('edit', 'Edit')}
      ${d.state === 'draft' && d.latest && !approved && !asked ? button('approval', 'Ask to sign it', {}, 'small primary') : ''}
      ${d.state === 'draft' && approved ? button('signed', 'File the signed copy', {}, 'small primary') : ''}${button('end', 'It has ended')}</div>` : '')}
    ${panel('Versions', table([
      ['Version', (v) => html`${v.number} ${v.is_signed ? pill('signed') : ''}<div class="muted">${v.filename}</div>`], ['What changed', (v) => v.note],
      ['Added', (v) => html`${dateTime(v.added_at)}<div class="muted">${v.added_by}</div>`],
      ['', (v) => (v.removed_reason ? html`<span class="muted">Removed: ${v.removed_reason}</span>` : html`<div class="inline-actions">${button('get', 'Download', { number: v.number, name: v.filename })}${live && /\.pdf$/i.test(v.filename) ? button('read', 'Read its dates', { number: v.number }) : ''}
        ${founder && can('fundraising.write') ? button('room', 'Copy to data room', { number: v.number }) : ''}${founder ? button('remove', 'Remove file', { number: v.number }) : ''}</div>`)],
    ], d.versions, 'No file yet.'), live ? button('version', 'Add version', {}, 'primary') : '')}
    ${d.access === 'confidential' ? panel('Who may see it', html`${table([
      ['Person', (r) => r.name], ['May', (r) => (r.can_change ? 'read and change' : 'read')],
    ], d.readers, 'Only its owner and the founders.')}`, d.can_manage ? button('readers', 'Change') : '') : ''}
    ${history.length ? panel('What happened to it', table([
      ['When', (e) => dateTime(e.occurred_at)], ['Who', (e) => e.actor], ['What', (e) => html`${words(e.action.split('.')[1])}${e.changes?.version ? `, number ${e.changes.version.to ?? e.changes.version.from}` : ''}`],
    ], history)) : ''}`, {
    edit: () => ask('Edit document', fields(d, owners, projects).filter((f) => d.can_manage || !['access', 'owner_id'].includes(f.name)), (v) => send('patch', '', v)),
    read: async ({ number }) => {
      const { found } = await api.get(`${url}/versions/${number}/dates`);
      if (!Object.keys(found).length) throw new Error('No date with a clear meaning was found. Type them in.');
      const read = Object.fromEntries(Object.entries(found).map(([k, f]) => [k, f.value]));
      const known = ['signed_on', 'starts_on', 'expires_on', 'notice_by', 'renews_itself'];
      const shown = fields({ ...d, ...read }, owners, projects).filter((f) => known.includes(f.name) && found[f.name]);
      if (!shown.length) throw new Error(`Only when it was signed was found: ${read.signed_on}`);
      ask('Dates read from the file', shown.map((f) => ({ ...f, hint: `Read from: “${found[f.name].from}”. Check it against the document.` })), (v) => send('patch', '', v), 'Take these over');
    },
    approval: () => send('post', '/request-approval', undefined, 'A founder decides'),
    signed: () => ask('File the signed copy', [
      { name: 'signed_on', label: 'Signed on', type: 'date', required: true, value: today() }, { name: 'file', label: 'Signed file, up to 15 MB', type: 'file', required: true },
    ], async ({ file, signed_on }) => { await api.upload(`${url}/signed`, file, { filename: file.name, signed_on }); reload(); }, 'File it'),
    end: () => ask('This document has ended', [{ name: 'reason', label: 'Why', type: 'textarea', required: true }], (v) => send('post', '/end', v), 'Mark as ended'),
    version: () => ask('Add version', [
      { name: 'file', label: 'File, up to 15 MB', type: 'file', required: true }, { name: 'note', label: 'What changed', type: 'textarea', required: true },
    ], async ({ file, note }) => { await api.upload(`${url}/versions`, file, { filename: file.name, note }); reload(); }, 'Add'),
    get: async ({ number, name }) => { await download(`${url}/versions/${number}`, name); reload(); },
    room: ({ number }) => ask('Copy to the data room', [
      { name: 'category', label: 'Area', required: true, options: ['Business', 'Financial', 'Legal', 'Product', 'Team', 'Market'], hint: 'It stays internal there until it is cleared for investors.' },
    ], (v) => send('post', '/data-room', { ...v, version: number }, 'Copied. It is still internal.'), 'Copy'),
    remove: ({ number }) => ask('Remove this file for good', [{ name: 'reason', label: 'Why it should never have been stored', required: true }], (v) => send('post', `/versions/${number}/remove`, v), 'Remove'),
    readers: () => {
      const others = owners.filter(([uid]) => uid !== d.owner_id);
      ask('Who may see it', [
        { name: 'read', label: 'May read', type: 'checks', value: d.readers.map((r) => r.user_id), options: others },
        { name: 'change', label: 'May also change', type: 'checks', value: d.readers.filter((r) => r.can_change).map((r) => r.user_id), options: others },
      ], (v) => send('put', '/readers', { readers: [...new Set([...v.read, ...v.change])].map((uid) => ({ user_id: uid, can_change: v.change.includes(uid) })) }));
    },
  });
}
