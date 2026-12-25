/* Building blocks shared by the company-operations screens.
 *
 * `html` escapes every value put into it, so a customer's name containing
 * markup shows as text. Pass markup through `raw` only when it was itself made
 * by `html`.
 */

import { api, escapeHtml } from './api.js';
import { state, toast } from './app.js';

class Raw {
  constructor(text) {
    this.text = text;
  }

  toString() {
    return this.text;
  }
}

export const raw = (text) => new Raw(text);

const render = (value) => {
  if (Array.isArray(value)) return value.map(render).join('');
  if (value instanceof Raw) return value.text;
  return value === null || value === undefined || value === false ? '' : escapeHtml(value);
};

export function html(parts, ...values) {
  return raw(parts.reduce((out, part, i) => out + render(values[i - 1]) + part));
}

export const words = (value) => String(value ?? '').replaceAll('_', ' ');

export const can = (permission) => state.me?.permissions.includes(permission) ?? false;

const TONES = {
  bad: ['gave_up', 'expired', 'lost', 'rejected', 'declined', 'cancelled', 'overdue', 'no_bid', 'not_awarded', 'no', 'unverified', 'blocked', 'withdrawn', 'passed', 'negative', 'late', 'bounce', 'unsubscribe', 'critical', 'over_budget', 'run_out', 'void', 'ineligible', 'not_met', 'no_bill', 'differs', 'over_the_limit', 'none', 'blocking'],
  warn: ['failed', 'off', 'running', 'to_check', 'suitable_with_conditions', 'to_review', 'due_soon', 'renewal_due', 'submitted_for_check', 'recorded', 'confidential', 'pending', 'paused', 'soft_circled', 'verbal', 'hard', 'soft_circle', 'preparing', 'clarification', 'in_gmail_drafts', 'sending_unclear', 'queued', 'pending_approval', 'nurture', 'undetermined', 'unknown', 'reserved', 'draft', 'review', 'low', 'potentially_eligible', 'requires_manual_verification', 'insufficient_information', 'assumption', 'plan', 'check', 'forthcoming', 'closed', 'stopping', 'draft_only', 'controlled', 'suggested', 'undecided', 'not_in_use', 'weak', 'substantive', 'opinion'],
  ok: ['on', 'succeeded', 'suitable', 'reviewed', 'applies', 'won', 'issued', 'published', 'accepted', 'approved', 'executed', 'completed', 'can_bid', 'yes', 'awarded', 'sent', 'qualified', 'engaged', 'confirmed', 'high', 'converted', 'active', 'replied', 'positive', 'meeting_requested', 'deck_requested', 'approval', 'signed', 'in_force', 'paid', 'finished', 'received', 'wired', 'committed', 'investors', 'verified', 'eligible', 'met', 'open', 'matched', 'final', 'likely', 'fed', 'strong', 'moderate'],
};

export function pill(value) {
  const key = String(value ?? '').toLowerCase().replaceAll(' ', '_');
  const tone = Object.keys(TONES).find((t) => TONES[t].includes(key)) ?? 'neutral';
  return value ? html`<span class="pill ${tone}">${words(value)}</span>` : '';
}

/** A table. Columns are [heading, cell(row), 'num' for right-aligned]. */
export function table(columns, rows, empty = 'Nothing here yet.') {
  if (!rows.length) return html`<p class="empty">${empty}</p>`;
  return html`<div class="table-wrap"><table>
    <thead><tr>${columns.map(([name, , cls]) => html`<th class="${cls}">${name}</th>`)}</tr></thead>
    <tbody>${rows.map(
      (row) => html`<tr>${columns.map(
        ([, cell, cls]) => html`<td class="${cls}">${cell(row) || '—'}</td>`,
      )}</tr>`,
    )}</tbody></table></div>`;
}

export const button = (action, label, data = {}, cls = 'small') =>
  html`<button type="button" class="${cls}" data-action="${action}" data-args="${JSON.stringify(
    data,
  )}">${label}</button>`;

export const panel = (title, body, action = '') =>
  html`<div class="panel"><div class="panel-head"><h2>${title}</h2>${action}</div>${body}</div>`;

export const facts = (pairs) => html`<dl class="facts">${pairs
  .filter(([, value]) => value !== null && value !== undefined && value !== false && value !== '')
  .map(([name, value]) => html`<div><dt>${name}</dt><dd>${value}</dd></div>`)}</dl>`;

export const sourceLink = (row) =>
  /^https?:\/\//.test(row.source_url ?? '')
    ? html`<a href="${row.source_url}" target="_blank" rel="noopener noreferrer">source</a>`
    : '';

/** Show a view and connect its buttons. `actions` maps data-action to a function. */
export function show(host, markup, actions = {}) {
  host.innerHTML = render(markup);
  for (const node of host.querySelectorAll('[data-action]')) {
    node.addEventListener('click', async () => {
      node.disabled = true;
      try {
        await actions[node.dataset.action](JSON.parse(node.dataset.args || '{}'));
      } catch (error) {
        toast(error.message, 'bad');
      } finally {
        node.disabled = false;
      }
    });
  }
}

function field({ name, label, type = 'text', value, options, required, hint, step, ideas }) {
  const id = `f-${name}`;
  const attrs = raw(required ? 'required' : '');
  let input;
  if (type === 'checks') {
    input = html`${options.map(([key, text]) => html`<label class="check"><input type="checkbox"
      name="${name}" value="${key}" ${raw(value?.includes(key) ? 'checked' : '')}> ${text}</label>`)}`;
  } else if (options) {
    input = html`<select id="${id}" name="${name}" ${attrs}>
      ${required && value !== undefined && value !== null
        ? '' : html`<option value="">${required ? 'Choose…' : '—'}</option>`}
      ${options.map((o) => {
        const [key, text] = Array.isArray(o) ? o : [o, words(o)];
        return html`<option value="${key}" ${raw(
          String(key) === String(value ?? '') ? 'selected' : '',
        )}>${text}</option>`;
      })}</select>`;
  } else if (type === 'textarea') {
    input = html`<textarea id="${id}" name="${name}" ${attrs}>${value ?? ''}</textarea>`;
  } else if (type === 'checkbox') {
    input = html`<input id="${id}" name="${name}" type="checkbox" ${raw(value ? 'checked' : '')}>`;
  } else {
    input = html`<input id="${id}" name="${name}" type="${type}" value="${value ?? ''}"
      ${step ? html`step="${step}"` : ''} ${ideas ? html`list="${id}-ideas"` : ''} ${attrs} autocomplete="off">
      ${ideas ? html`<datalist id="${id}-ideas">${ideas.map((i) => html`<option value="${i}"></option>`)}</datalist>` : ''}`;
  }
  return html`<div class="field"><label for="${id}">${label}</label>${input}
    ${hint ? html`<p class="hint">${hint}</p>` : ''}</div>`;
}

/** Ask for some values in a dialog. `save` gets them; an error keeps it open. */
export function ask(title, fields, save, submitLabel = 'Save') {
  const dialog = document.createElement('dialog');
  dialog.innerHTML = render(html`<form method="dialog"><h2>${title}</h2>
    ${fields.map(field)}
    <p class="error" role="alert" hidden></p>
    <div class="inline-actions"><button class="primary" type="submit">${submitLabel}</button>
    <button type="button" data-close>Cancel</button></div></form>`);
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
  const form = dialog.querySelector('form');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const values = {};
    for (const f of fields) {
      // Not `form.elements[name]`: there a field called "item" finds a method.
      const input = form.querySelector(`[name="${f.name}"]`);
      if (f.type === 'checks') {
        values[f.name] = [...form.querySelectorAll(`[name="${f.name}"]:checked`)].map((n) => (f.text ? n.value : Number(n.value)));
      } else if (f.type === 'checkbox') values[f.name] = input.checked;
      else if (f.type === 'file') [values[f.name]] = input.files;
      else if (input.value !== '') {
        // Money stays a string. Only ids and whole numbers become numbers.
        values[f.name] = f.whole ? Number.parseInt(input.value, 10) : input.value;
      } else if (f.clear) values[f.name] = null;
    }
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
      await save(values);
      dialog.close();
    } catch (error) {
      const note = form.querySelector('.error');
      note.textContent = error.message;
      note.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
  dialog.showModal();
}

/** Fetch a file and hand it to the browser to save. */
export async function download(path, name) {
  const url = URL.createObjectURL(await api.file(path));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Active colleagues, as options for an owner or assignee field. */
export async function people() {
  const { items } = await api.get('/api/people');
  return items.map((p) => [p.id, p.full_name]);
}

/** Show again whatever is on screen, after something changed. */
export const reload = () => window.dispatchEvent(new HashChangeEvent('hashchange'));

export const subtabs = (base, names, current) => html`<nav class="subtabs">${names.map(
  (n) => html`<a href="#/${base}/${n}" class="${n === current ? 'active' : ''}">${words(n)}</a>`,
)}</nav>`;
