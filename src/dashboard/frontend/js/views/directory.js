/* Directory: everyone on both sides, with tags, own fields, saved lists and duplicates. */

import { api } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';

const D = '/api/directory';
const NAMES = { investor: 'investors', investor_person: 'investor_people', company: 'companies', contact: 'contacts' };
const TABS = { sales: ['company', 'contact'], fundraising: ['investor', 'investor_person'] };
const tagsOf = (text) => (text ?? '').split(',').map((t) => t.trim()).filter(Boolean);
/** What is being looked for, kept while moving between screens. */
const looking = {};

export async function renderDirectory(host, [tab = 'everyone', part] = []) {
  const kinds = Object.entries(TABS).filter(([area]) => can(`${area}.read`)).flatMap(([, k]) => k);
  const kind = Object.keys(NAMES).find((k) => NAMES[k] === tab && kinds.includes(k));
  const nav = html`<h1>Directory</h1>${subtabs('directory', ['everyone', ...kinds.map((k) => NAMES[k])], tab)}`;
  if (!kind) await renderEveryone(host, nav);
  else if (part === 'duplicates') await renderDuplicates(host, nav, kind);
  else await renderKind(host, nav, kind);
}

const searchFor = (key, label) => ask(label, [{ name: 'q', label: 'Name, address or website', value: looking[key]?.q }], async (v) => {
  looking[key] = { ...looking[key], q: v.q };
  reload();
}, 'Search');

async function renderEveryone(host, nav) {
  const q = looking.everyone?.q;
  const { items } = await api.get(D, q ? { q } : {});
  show(host, html`${nav}<p class="muted">Investors and customers together. Each side keeps its own records and rules.</p>
    ${panel(q ? `Matching "${q}"` : 'Everyone', table([
      ['Name', (r) => (r.link ? html`<a href="${r.link}">${r.name}</a>` : r.name)], ['Role', (r) => r.title], ['Organisation', (r) => r.organisation],
      ['Email', (r) => html`${r.email} ${r.on_both_sides ? pill('investor and customer') : ''}`], ['Side', (r) => words(r.side)],
    ], items, 'Nobody found.'), html`<div class="inline-actions">${button('find', 'Search')}${q ? button('all', 'Show all') : ''}</div>`)}`, {
    find: () => searchFor('everyone', 'Search everyone'),
    all: () => { delete looking.everyone; reload(); },
  });
}

async function renderKind(host, nav, kind) {
  const { q, tags = [] } = looking[kind] ?? {};
  const query = new URLSearchParams([...(q ? [['q', q]] : []), ...tags.map((t) => ['tag', t])]);
  const [{ items: kinds, lists }, { items, total }] = await Promise.all([
    api.get(`${D}/kinds`), api.get(`${D}/${kind}?limit=200&${query}`),
  ]);
  const about = kinds.find((k) => k.kind === kind);
  const fields = about.fields.filter((f) => f.is_active);
  const person = kind === 'investor_person' || kind === 'contact';
  const looked = q || tags.length;
  const go = (value) => { looking[kind] = value; reload(); };
  const at = (id) => items.find((i) => i.id === id);
  show(host, html`${nav}
    <div class="inline-actions">${lists.filter((l) => l.kind === kind).map((l) => html`${button('open', l.name, { id: l.id })}`)}
      ${about.tags.map((t) => button('tag', `#${t.tag} (${t.count})`, { tag: t.tag }))}</div>
    ${panel(`${words(NAMES[kind])} (${total})`, html`
      ${looked ? html`<p class="muted">Showing ${q ? `"${q}"` : 'all'}${tags.length ? ` tagged ${tags.join(' and ')}` : ''}.</p>` : ''}
      ${table([
        ['Name', (r) => html`<a href="${r.link}">${r.label}</a><div class="muted">${r.title}</div>`],
        ...(person ? [['Organisation', (r) => r.organisation], ['Email', (r) => r.work_email ?? r.email]] : [['Website', (r) => r.website ?? r.domain]]),
        ['Tags', (r) => r.tags.join(', ')],
        ...fields.map((f) => [f.label, (r) => r.values[f.id]]),
        ['', (r) => about.can_write && html`<div class="inline-actions">${button('retag', 'Tags', { id: r.id })}${fields.length ? button('fill', 'Fields', { id: r.id }) : ''}
          ${about.can_merge && person ? button('erase', 'Erase', { id: r.id }) : ''}</div>`],
      ], items, 'None found.')}`, html`<div class="inline-actions">${button('find', 'Search')}${looked ? button('all', 'Show all') : ''}
        <a href="#/directory/${NAMES[kind]}/duplicates">Duplicates</a>
        ${about.can_write ? html`${looked ? button('save', 'Save this list') : ''}${button('field', 'Add a field')}${button('export', 'Export CSV')}` : ''}</div>`)}
    ${about.can_write && about.fields.length ? panel('Own fields', table([
      ['Field', (f) => f.label], ['Type', (f) => words(f.type)], ['Options', (f) => f.options?.join(', ')],
      ['', (f) => button('toggle', f.is_active ? 'Hide' : 'Show', { id: f.id, on: !f.is_active })],
    ], about.fields)) : ''}
    ${about.can_write && lists.some((l) => l.kind === kind) ? panel('Saved lists', table([
      ['List', (l) => l.name], ['Looks for', (l) => [l.query, ...l.tags.map((t) => `#${t}`)].filter(Boolean).join(', ')], ['By', (l) => l.created_by],
      ['', (l) => button('drop', 'Remove', { id: l.id })],
    ], lists.filter((l) => l.kind === kind))) : ''}`, {
    find: () => searchFor(kind, `Search ${words(NAMES[kind])}`),
    all: () => go({}),
    open: ({ id }) => { const l = lists.find((x) => x.id === id); go({ q: l.query, tags: l.tags }); },
    tag: ({ tag }) => go({ q, tags: tags.includes(tag) ? tags.filter((t) => t !== tag) : [...tags, tag] }),
    retag: ({ id }) => ask(`Tags for ${at(id).label}`, [{ name: 'tags', label: 'Tags, separated by commas', value: at(id).tags.join(', ') }], async (v) => {
      await api.put(`${D}/${kind}/${id}/tags`, { tags: tagsOf(v.tags) });
      reload();
    }),
    fill: ({ id }) => ask(at(id).label, fields.map((f) => ({
      name: String(f.id), label: f.label, value: at(id).values[f.id], clear: true,
      ...(f.type === 'choice' ? { options: f.options.map((o) => [o, o]) } : { type: f.type === 'date' ? 'date' : 'text' }),
    })), async (values) => {
      await api.put(`${D}/${kind}/${id}/fields`, { values });
      reload();
    }),
    erase: ({ id }) => ask(`Erase ${at(id).label}`, [
      { name: 'reason', label: 'Why, without repeating personal details', type: 'textarea', required: true,
        hint: 'Removes their name, contact details, notes and the text of messages, and stops anyone writing to them. Check meeting notes, lead notes and files yourself. It cannot be undone.' },
    ], async (v) => {
      await api.post(`${D}/${kind}/${id}/erase`, v);
      toast('Erased');
      reload();
    }, 'Erase'),
    field: () => ask('Add a field', [
      { name: 'label', label: 'Name', required: true },
      { name: 'type', label: 'Type', required: true, options: ['text', 'number', 'date', 'choice'], value: 'text' },
      { name: 'options', label: 'Options, for a choice, separated by commas' },
    ], async (v) => {
      await api.post(`${D}/fields`, { ...v, kind, options: v.options ? tagsOf(v.options) : null });
      reload();
    }),
    toggle: async ({ id, on }) => { await api.patch(`${D}/fields/${id}`, { is_active: on }); reload(); },
    save: () => ask('Save this list', [{ name: 'name', label: 'Name', required: true }], async (v) => {
      await api.post(`${D}/lists`, { ...v, kind, query: q ?? null, tags });
      reload();
    }),
    drop: async ({ id }) => { await api.del(`${D}/lists/${id}`); reload(); },
    export: async () => {
      const url = URL.createObjectURL(await api.file(`${D}/${kind}/export?${query}`, 'POST'));
      const a = document.createElement('a');
      a.href = url;
      a.download = `${NAMES[kind]}.csv`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      toast('Exported. The export is recorded.');
    },
  });
}

async function renderDuplicates(host, nav, kind) {
  const [{ items }, { items: kinds }] = await Promise.all([api.get(`${D}/${kind}/duplicates`), api.get(`${D}/kinds`)]);
  const about = kinds.find((k) => k.kind === kind);
  const one = (r) => html`<a href="${r.link}">${r.label}</a><div class="muted">${[r.title, r.organisation, r.work_email ?? r.email ?? r.website ?? r.domain].filter(Boolean).join(', ')}</div>`;
  show(host, html`${nav}${panel('Possible duplicates', html`<p class="muted">These only look alike. Merging moves everything to the record you keep,
      and cannot be undone.</p>${table([
    ['Why', (p) => p.reason], ['First', (p) => one(p.first)], ['Second', (p) => one(p.second)],
    ['', (p) => html`<div class="inline-actions">${about.can_merge ? html`${button('merge', 'Keep first', { keep: p.first.id, other: p.second.id, name: p.first.label })}
      ${button('merge', 'Keep second', { keep: p.second.id, other: p.first.id, name: p.second.label })}` : ''}
      ${about.can_write ? button('apart', 'Not the same', { keep: p.first.id, other: p.second.id }) : ''}</div>`],
  ], items, 'None found.')}`)}`, {
    merge: ({ keep, other, name }) => ask(`Merge into ${name}`, [{ name: 'reason', label: 'How do you know they are the same?', type: 'textarea', required: true }], async (v) => {
      await api.post(`${D}/${kind}/merge`, { keep_id: keep, other_id: other, ...v });
      toast('Merged');
      reload();
    }, 'Merge'),
    apart: async ({ keep, other }) => { await api.post(`${D}/${kind}/separate`, { keep_id: keep, other_id: other }); reload(); },
  });
}
