/* The way into the content studio, whose pages live beside this interface at /admin. */

import { api } from '../api.js';
import { html, show } from '../ui.js';

const HOME = '/admin/pipeline';

export async function renderStudio(host) {
  show(host, html`<div class="spinner">Opening the content studio…</div>`);
  await api.post('/api/marketing/studio/open', {});
  const next = new URLSearchParams(window.location.hash.split('?')[1] ?? '').get('next') ?? HOME;
  // Only a page of the studio itself, never an address somebody put in a link.
  const known = /^\/(admin|approvals)(\/|$|\?)/.test(next);
  window.location.replace(known ? next : HOME);
}
