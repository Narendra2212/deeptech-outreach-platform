/* Skills: the agent skill catalogue. */

import { api, escapeHtml } from '../api.js';

export async function renderSkills(host) {
  const pack = sessionStorage.getItem('aerora.skillPack') ?? '';
  const includeRestricted =
    sessionStorage.getItem('aerora.skillRestricted') === 'true';

  const skills = await api.get('/api/skills', {
    pack: pack || undefined,
    include_restricted: includeRestricted ? 'true' : undefined,
  });

  const items = skills.items ?? [];
  const packs = [...new Set(items.map((s) => s.pack))].sort();

  host.innerHTML = `
    <h1>Skills</h1>
    <p class="muted">
      Agent instructions imported from upstream projects. Restricted skills are
      available as reference but withheld from agent selection.
    </p>

    <div class="panel">
      <div class="row">
        <div class="field" style="margin:0; flex:1 1 220px">
          <label for="pack">Pack</label>
          <select id="pack">
            <option value="">All packs</option>
            ${['cfo', 'fundraising', 'investor_relations', 'investor_research']
              .map(
                (p) =>
                  `<option value="${p}" ${p === pack ? 'selected' : ''}>${p}</option>`,
              )
              .join('')}
          </select>
        </div>
        <div class="field" style="margin:0">
          <label for="restricted">
            <input type="checkbox" id="restricted" style="width:auto"
                   ${includeRestricted ? 'checked' : ''} />
            Include restricted
          </label>
        </div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head">
        <h2 style="margin:0">${items.length} skills</h2>
        <span class="muted">${packs.join(', ')}</span>
      </div>
      <table>
        <thead>
          <tr><th>Skill</th><th>Pack</th><th>Needs</th><th>Produces</th><th></th></tr>
        </thead>
        <tbody>
          ${items.map(rowMarkup).join('')}
        </tbody>
      </table>
    </div>
  `;

  host.querySelector('#pack').addEventListener('change', (event) => {
    sessionStorage.setItem('aerora.skillPack', event.target.value);
    renderSkills(host);
  });

  host.querySelector('#restricted').addEventListener('change', (event) => {
    sessionStorage.setItem('aerora.skillRestricted', String(event.target.checked));
    renderSkills(host);
  });

  for (const button of host.querySelectorAll('.show-skill')) {
    button.addEventListener('click', async () => {
      const row = host.querySelector(`#skill-${CSS.escape(button.dataset.name)}`);
      if (!row) return;
      row.hidden = !row.hidden;

      if (!row.hidden && !row.dataset.loaded) {
        const cell = row.querySelector('td');
        cell.innerHTML = '<div class="spinner">Loading…</div>';
        try {
          const skill = await api.get(
            `/api/skills/${encodeURIComponent(button.dataset.name)}`,
          );
          cell.innerHTML = `
            ${
              skill.restricted
                ? `<div class="banner bad"><strong>Restricted.</strong>
                     ${escapeHtml(skill.restriction_reason ?? '')}</div>`
                : ''
            }
            <pre class="output">${escapeHtml(skill.instructions ?? '')}</pre>`;
          row.dataset.loaded = 'true';
        } catch (error) {
          cell.innerHTML = `<div class="banner bad">${escapeHtml(error.message)}</div>`;
        }
      }
    });
  }
}

function rowMarkup(skill) {
  return `
    <tr>
      <td>
        <strong>${escapeHtml(skill.name)}</strong>
        ${skill.restricted ? '<span class="pill bad">restricted</span>' : ''}
        <div class="muted" style="font-size:13px">${escapeHtml(
          (skill.description ?? '').slice(0, 160),
        )}</div>
      </td>
      <td class="muted">${escapeHtml(skill.pack)}${
        skill.category ? ` / ${escapeHtml(skill.category)}` : ''
      }</td>
      <td class="muted" style="font-size:13px">${(skill.inputs_required ?? [])
        .slice(0, 3)
        .map(escapeHtml)
        .join('<br />')}</td>
      <td class="muted" style="font-size:13px">${(skill.deliverables ?? [])
        .slice(0, 3)
        .map(escapeHtml)
        .join('<br />')}</td>
      <td><button class="link small show-skill" data-name="${escapeHtml(
        skill.name,
      )}">Read</button></td>
    </tr>
    <tr id="skill-${escapeHtml(skill.name)}" hidden><td colspan="5"></td></tr>`;
}
