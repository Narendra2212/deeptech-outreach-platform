/* Marketing: one brief becomes several texts, each checked, approved and published by a person. */

import { api, date } from '../api.js';
import { toast } from '../app.js';
import { ask, button, can, download, facts, html, panel, pill, reload, show, subtabs, table, words } from '../ui.js';

const M = '/api/marketing';
const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
const nav = (tab) => html`<h1>Marketing</h1>${subtabs('marketing', ['briefs', 'calendar', 'plans', 'results'], tab)}`;
const titled = (key) => words(key).replace(/^./, (c) => c.toUpperCase());
const outputLink = (o) => html`<a href="#/marketing/outputs/${String(o.id)}">${o.title ?? o.topic}</a>`;

export async function renderMarketing(host, [tab = 'briefs', id] = []) {
  if (tab === 'outputs' && Number(id)) await renderOutput(host, id);
  else if (tab === 'briefs' && Number(id)) await renderBrief(host, id);
  else if (tab === 'calendar') await renderCalendar(host);
  else if (tab === 'plans') await renderPlans(host);
  else if (tab === 'results') await renderResults(host);
  else await renderBriefs(host);
}

/* -- the brief ------------------------------------------------------------------ */

const lines = (text) => (text ?? '').split('\n').map((l) => l.trim()).filter(Boolean);
/** "A point | https://source" on each line. */
const readPoints = (text) => lines(text).map((l) => {
  const at = l.search(/\|\s*https?:\/\//);
  return at < 0 ? { text: l } : { text: l.slice(0, at).trim(), source_url: l.slice(at + 1).trim() };
});
const showPoints = (points) => points.map((p) => (p.source_url ? `${p.text} | ${p.source_url}` : p.text)).join('\n');

const choiceFields = (o, v) => [
  { name: 'formats', label: 'What to make', type: 'checks', text: true, value: v.formats ?? ['post'], options: o.formats.map((f) => [f, words(f)]) },
  { name: 'channels', label: 'For which platforms', type: 'checks', text: true, value: v.channels ?? ['linkedin'],
    options: o.channels.map((c) => [c.key, `${c.label} (${c.formats.map(words).join(' or ')})`]) },
];
const styleFields = (o, v) => [
  { name: 'angle', label: 'Angle', required: true, value: v.angle ?? 'educational', options: Object.entries(o.angles).map(([k, t]) => [k, `${words(k)}: ${t}`]) },
  { name: 'audience', label: 'Who it is for', value: v.audience, clear: true, hint: 'For example: maintenance heads of cement plants' },
  { name: 'product_id', label: 'Product', whole: true, value: v.product_id, clear: true,
    options: o.products.map((p) => [p.id, `${p.name} (${p.verified} verified claims)`]), hint: 'Only its verified claims are used.' },
  { name: 'call_to_action', label: 'What the reader should do', value: v.call_to_action, clear: true },
  { name: 'link', label: 'Link', type: 'url', value: v.link, clear: true, hint: 'Tagged for each platform, so website statistics show where a visit came from.' },
  { name: 'instructions', label: 'Other wishes', type: 'textarea', value: v.instructions, clear: true },
  { name: 'theme', label: 'Look of the slides', required: true, value: v.theme ?? 'signal', options: o.themes },
];
const topicFields = (v) => [
  { name: 'topic', label: 'Topic', required: true, value: v.topic },
  { name: 'message', label: 'Main message', type: 'textarea', value: v.message, clear: true, hint: 'What the reader should take away.' },
  { name: 'points', label: 'Points to use, one on each line', type: 'textarea', value: showPoints(v.points ?? []),
    hint: 'Add " | https://…" after a point to give its source. A figure without one is pointed out to the approver.' },
];

/** Write every output still waiting, one after another, so each failure stands alone. */
async function writeAll(outputs) {
  let failed = 0;
  for (const o of outputs) {
    toast(`Writing for ${o.label}…`);
    try {
      await api.post(`${M}/outputs/${o.id}/write`, {});
    } catch (error) {
      failed += 1;
      toast(`${o.label}: ${error.message}`, 'bad');
    }
  }
  if (!failed) toast('Drafts are ready');
}
const unwritten = (run) => run.outputs.filter((o) => ['pending', 'failed'].includes(o.state));

async function renderBriefs(host) {
  const [{ items, total }, options] = await Promise.all([api.get(`${M}/briefs`), api.get(`${M}/options`)]);
  show(host, html`${nav('briefs')}
    <div class="banner"><strong>Content studio</strong>
      <div>News, posts, carousels, videos and articles made by AI, reviewed in one inbox and published to your accounts.</div>
      <p><a class="btn primary" href="#/studio">Open the content studio</a></p></div>
    ${panel(`Briefs (${total})`, table([
    ['Topic', (r) => html`<a href="#/marketing/briefs/${String(r.id)}">${r.topic}</a><div class="muted">${words(r.angle)}${r.plan_id ? ', from a plan' : ''}</div>`],
    ['Pieces', (r) => html`${r.outputs.map((o) => html`<div><a href="#/marketing/outputs/${String(o.id)}">${o.label} ${words(o.format)}</a> ${pill(o.state)}</div>`)}`],
    ['Added', (r) => html`${date(r.created_at)}<div class="muted">${r.created_by}</div>`],
  ], items, 'No briefs yet.'), can('marketing.write') ? button('add', 'New brief', {}, 'primary') : '')}
    <p class="hint">Drafts use only the brief, public company facts and verified product claims. Nothing is posted from here:
      someone else approves the exact text, then a person publishes it and records the link.</p>`, {
    add: () => ask('New brief', [...topicFields({}), ...choiceFields(options, {}), ...styleFields(options, {})], async (v) => {
      const run = await api.post(`${M}/briefs`, { ...v, points: readPoints(v.points) });
      window.location.hash = `#/marketing/briefs/${run.id}`;
      await writeAll(unwritten(run));
      reload();
    }, 'Write drafts'),
  });
}

async function renderBrief(host, id) {
  const url = `${M}/briefs/${id}`;
  const [run, options] = await Promise.all([api.get(url), api.get(`${M}/options`)]);
  const writer = can('marketing.write');
  const settled = run.outputs.some((o) => ['pending_approval', 'approved', 'rejected', 'published'].includes(o.state));
  const waiting = unwritten(run);
  show(host, html`${nav('briefs')}${panel(run.topic, html`${facts([
    ['Main message', run.message], ['Angle', words(run.angle)], ['For', run.audience],
    ['Product', options.products.find((p) => p.id === run.product_id)?.name], ['Reader should', run.call_to_action],
    ['Link', run.link], ['Other wishes', run.instructions], ['Look of the slides', run.theme],
  ])}${run.points.length ? html`<h3>Points</h3><ul>${run.points.map((p) => html`<li>${p.text}
      ${p.source_url ? html`<a href="${p.source_url}" target="_blank" rel="noopener noreferrer">source</a>` : html`<span class="muted">no source</span>`}</li>`)}</ul>` : ''}`,
  writer ? html`<div class="inline-actions">${settled ? '' : button('edit', 'Change brief')}
    ${waiting.length ? button('write', `Write ${waiting.length} missing`, {}, 'small primary') : ''}</div>` : '')}
    ${panel('Pieces', table([
      ['Piece', (o) => html`<a href="#/marketing/outputs/${String(o.id)}">${o.label} ${words(o.format)}</a>`],
      ['State', (o) => html`${pill(o.state)}<div class="muted">${o.note}</div>`], ['Written by', (o) => (o.written_by === 'template' ? "the platform's own text" : o.written_by)],
      ['Planned', (o) => o.planned_on], ['Online', (o) => o.published_on],
    ], run.outputs))}`, {
    write: async () => {
      await writeAll(waiting);
      reload();
    },
    edit: () => ask('Change brief', [...topicFields(run), ...styleFields(options, run)], async (v) => {
      await api.patch(url, { ...v, points: readPoints(v.points) });
      toast('Saved. Drafts already written change only when they are written again.');
      reload();
    }),
  });
}

/* -- one piece --------------------------------------------------------------------- */

/** Pictures need the sign-in header, so they are fetched and shown as data. */
async function loadSlides(host, id, count) {
  const box = host.querySelector('#slides');
  for (let n = 1; box && n <= count; n += 1) {
    try {
      const blob = await api.file(`${M}/outputs/${id}/slides/${n}`);
      const image = document.createElement('img');
      image.alt = `Slide ${n}`;
      image.src = await new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.readAsDataURL(blob);
      });
      box.append(image);
    } catch (error) {
      box.append(Object.assign(document.createElement('p'), { className: 'error', textContent: error.message }));
      return;
    }
  }
}

const MEASURES = ['views', 'reactions', 'comments', 'clicks', 'enquiries'];

async function renderOutput(host, id) {
  const url = `${M}/outputs/${id}`;
  const o = await api.get(url);
  const writer = can('marketing.write');
  const open = !['published', 'cancelled'].includes(o.state);
  const act = async (path, body, done) => {
    await api.post(`${url}/${path}`, body);
    if (done) toast(done);
    reload();
  };
  const publish = (title, v) => ask(title, [
    { name: 'published_on', label: 'Date it went online', type: 'date', required: true, value: v.published_on ?? today() },
    { name: 'published_url', label: 'Link to it', type: 'url', value: v.published_url },
  ], (values) => act('published', values));

  const steps = html`<div class="inline-actions">
    ${o.body ? button('copy', o.format === 'carousel' ? 'Copy caption' : 'Copy text') : ''}
    ${o.slides ? button('zip', 'Download slides') : ''}
    ${writer && open ? html`${o.body ? button('edit', 'Edit') : ''}${button('write', o.body ? 'Write again' : 'Write', {}, o.body ? 'small' : 'small primary')}
      ${button('plan', o.planned_on ? 'Change date' : 'Plan a date')}` : ''}
    ${writer && o.state === 'draft' ? button('submit', 'Request approval', {}, 'small primary') : ''}
    ${writer && o.state === 'approved' ? button('published', 'I published it', {}, 'small primary') : ''}
    ${writer && open ? button('cancel', 'Drop it') : ''}
    ${writer && o.state === 'published' ? html`${button('correct', 'Correct link')}${button('measure', 'Add figures', {}, 'small primary')}` : ''}</div>`;

  show(host, html`${nav('briefs')}<p><a href="#/marketing/briefs/${String(o.run_id)}">← ${o.topic}</a></p>
    ${panel(html`${o.title ?? o.topic} ${pill(o.state)}`, html`${facts([
      ['For', `${o.label}, ${words(o.format)}`], ['How to write it', o.how], ['Planned for', o.planned_on],
      ['Written by', o.written_by === 'template' ? "the platform's own text" : o.written_by],
      ['Online since', o.published_on && `${o.published_on}, recorded by ${o.published_by}`],
      ['Link', o.published_url && html`<a href="${o.published_url}" target="_blank" rel="noopener noreferrer">${o.published_url}</a>`],
      ['Decision', o.decision && `${o.decision.by}${o.decision.reason ? `: ${o.decision.reason}` : ''}`],
    ])}
      ${o.note ? html`<div class="banner warn">${o.note}</div>` : ''}
      ${o.state === 'pending_approval' ? html`<p class="muted">Someone else decides in their Inbox. Then publish it and record the link here.</p>` : ''}
      ${o.state === 'approved' ? html`<p class="muted">Approved. Copy it, publish it on ${o.label}, then press “I published it”.</p>` : ''}
      ${o.problems.length ? html`<h3>To fix before approval</h3><ul>${o.problems.map((p) => html`<li class="error">${p}</li>`)}</ul>` : ''}
      ${o.warnings.length ? html`<h3>To check</h3><ul>${o.warnings.map((p) => html`<li>${p}</li>`)}</ul>` : ''}
      ${o.slides ? html`<div id="slides" class="slides"></div><h3>Caption</h3><pre class="output">${o.caption}</pre>
        <details><summary>Text of the slides</summary><pre class="output">${o.body}</pre></details>`
        : o.body ? html`<pre class="output">${o.body}</pre>` : html`<p class="empty">Not written yet.</p>`}
      ${o.body ? html`<p class="hint">${String((o.slides ? o.caption : o.body).length)} of ${String(o.limit)} characters</p>` : ''}`, steps)}
    ${o.state === 'published' ? panel('Figures', table([
      ['On', (r) => r.on_date], ...MEASURES.map((m) => [titled(m), (r) => (r[m] === null ? '' : String(r[m])), 'num']), ['Note', (r) => r.note],
    ], o.results, 'None recorded yet.')) : ''}
    ${panel('What it rests on', table([
      ['Fact', (f) => html`<span class="wrap">${f.text}</span>`],
      ['', (f) => (f.kind === 'company' ? pill(f.checked ? 'verified' : 'unverified') : html`<span class="muted">${f.source_url ? 'from the brief, with a source' : 'from the brief, no source'}</span>`)],
    ], [...o.facts, ...o.points], 'Nothing recorded yet.'))}`, {
    copy: async () => {
      await navigator.clipboard.writeText(o.slides ? o.caption : o.body);
      toast(o.state === 'approved' ? 'Copied' : 'Copied. It is not approved yet.');
    },
    zip: () => download(`${url}/slides`, `carousel-${id}${['approved', 'published'].includes(o.state) ? '' : '-draft'}.zip`),
    edit: () => ask('Edit', [
      { name: 'title', label: 'Title, for our own use', required: true, value: o.title },
      { name: 'body', label: 'Text', type: 'textarea', required: true, value: o.body,
        hint: o.format === 'carousel' ? 'Start each slide with "## Heading". Lines starting with "- " become a list. The caption follows the line "Caption:".' : '' },
    ], async (v) => {
      await api.patch(url, { ...v, version: o.version });
      reload();
    }),
    write: () => (o.body ? ask('Write again', [{ name: 'instruction', label: 'What should change?', type: 'textarea',
      hint: 'Needs a language model. Leave empty to start again from the brief. The text there now is replaced.' }],
    (v) => act('write', v, 'Written'), 'Write') : act('write', {}, 'Written')),
    plan: () => ask('Plan a date', [{ name: 'planned_on', label: 'Publish on', type: 'date', value: o.planned_on, clear: true }], async (v) => {
      await api.patch(url, { ...v, version: o.version });
      reload();
    }),
    submit: () => act('submit', undefined, 'Sent for approval'),
    published: () => publish('I published it', {}),
    correct: () => publish('Correct the record', o),
    cancel: () => ask('Drop it', [{ name: 'reason', label: 'Reason', required: true }], (v) => act('cancel', v)),
    measure: () => ask('Add figures', [
      { name: 'on_date', label: 'Read on', type: 'date', required: true, value: today() },
      ...MEASURES.map((m) => ({ name: m, label: `${titled(m)}, in total`, type: 'number', whole: true })),
      { name: 'note', label: 'Note', type: 'textarea', hint: 'Leave a figure empty if you do not know it.' },
    ], (v) => act('results', v)),
  });
  await loadSlides(host, id, o.slides);
}

/* -- calendar, plans and results ------------------------------------------------------ */

async function renderCalendar(host) {
  const { items } = await api.get(`${M}/calendar`);
  const columns = [['Date', (o) => html`${o.on} ${o.late ? pill('late') : ''}`], ['Piece', outputLink],
    ['For', (o) => `${o.label}, ${words(o.format)}`], ['State', (o) => pill(o.state)]];
  show(host, html`${nav('calendar')}${panel('Planned', table(columns, items.filter((o) => !o.published_on).reverse(), 'Nothing is planned. Open a piece and choose a date.'))}
    ${panel('Published', table(columns, items.filter((o) => o.published_on), 'Nothing published yet.'))}`);
}

async function renderPlans(host) {
  const [{ items }, options] = await Promise.all([api.get(`${M}/plans`), api.get(`${M}/options`)]);
  const writer = can('marketing.write');
  const fields = (v) => [
    { name: 'name', label: 'Name', required: true, value: v.name },
    { name: 'topics', label: 'Topics, one on each line, in order', type: 'textarea', required: true, value: v.topics?.join('\n') },
    { name: 'every_days', label: 'Days between topics', type: 'number', required: true, whole: true, value: v.every_days ?? 7 },
    { name: 'next_on', label: 'Next topic on', type: 'date', required: true, value: v.next_on ?? today() },
    ...choiceFields(options, v), ...styleFields(options, v),
  ];
  show(host, html`${nav('plans')}${panel('Content plans', table([
    ['Plan', (p) => html`${p.name}<div class="muted">${p.channels.map(words).join(', ')}</div>`],
    ['Topics', (p) => html`${String(p.used)} of ${String(p.topics.length)} used<div class="muted">${p.topics[p.used] ? `Next: ${p.topics[p.used]}` : 'Add more topics to go on'}</div>`],
    ['Every', (p) => `${p.every_days} days`], ['Next on', (p) => p.is_active && p.next_on],
    ['', (p) => writer && html`<div class="inline-actions">${button('edit', 'Change', { id: p.id })}${button('toggle', p.is_active ? 'Pause' : 'Resume', { id: p.id })}</div>`],
  ], items, 'No plans yet.'), writer ? button('add', 'New plan', {}, 'primary') : '')}
    <p class="hint">Each morning the next topic of a plan that is due becomes drafts for you to check. Nothing is approved or published by itself.</p>`, {
    add: () => ask('New plan', fields({}), async (v) => {
      await api.post(`${M}/plans`, { ...v, topics: lines(v.topics) });
      reload();
    }),
    edit: ({ id }) => ask('Change plan', fields(items.find((p) => p.id === id)), async (v) => {
      await api.patch(`${M}/plans/${id}`, { ...v, topics: lines(v.topics) });
      reload();
    }),
    toggle: async ({ id }) => {
      await api.patch(`${M}/plans/${id}`, { is_active: !items.find((p) => p.id === id).is_active });
      reload();
    },
  });
}

async function renderResults(host) {
  const s = await api.get(`${M}/summary`);
  show(host, html`${nav('results')}${panel('By platform', table([
    ['Platform', (c) => c.label], ['Published', (c) => String(c.published), 'num'], ['With figures', (c) => String(c.measured), 'num'],
    ...MEASURES.map((m) => [titled(m), (c) => (c[m] === null ? '' : String(c[m])), 'num']),
  ], s.channels, 'Nothing published yet.'))}
    <p class="hint">Totals from the latest figures people entered for each piece. A dash means nobody recorded it. Add an enquiry as a lead in Sales too, so it is followed up.</p>`);
}
