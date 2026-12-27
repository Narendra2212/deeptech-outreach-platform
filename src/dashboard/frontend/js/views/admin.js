/* Administration: people, approval rules and the audit trail. */

import { api, date, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, facts, html, panel, people, pill, reload, show, subtabs, table, words } from '../ui.js';

export async function renderAdmin(host, [tab = 'people'] = []) {
  const nav = html`<h1>Administration</h1>${subtabs('admin', ['people', 'joining', 'teams', 'access', 'security', 'approvals', 'audit'], tab)}`;
  await { people: renderPeople, joining: renderJoining, teams: renderTeams, access: renderAccess, security: renderSecurity, approvals: renderPolicies, audit: renderAudit }[tab](host, nav);
}

/** A secret link, to be handed over by the administrator. Shown this once. */
function handOver(link, what) {
  ask(what, [{ name: 'link', label: 'Give them this link yourself. It is not shown again.', value: `${window.location.origin}${link}` }], async () => {}, 'Done');
}

const rolesField = (roles, value = []) => ({
  name: 'roles', label: 'Roles', type: 'checks', text: true, value, options: roles.map((r) => [r, words(r)]),
});
const some = (v) => { if (!v.roles.length) throw new Error('Choose at least one role'); return v; };

async function renderPeople(host, nav) {
  const { items, roles } = await api.get('/api/admin/users');
  const find = (id) => items.find((u) => u.id === id);
  const others = (id) => items.filter((u) => u.is_active && u.id !== id).map((u) => [u.id, u.full_name]);
  show(
    host,
    html`${nav}
      ${items.length ? '' : html`<div class="banner info">Nobody has an account yet. Create the
        founder first, then sign in as that person.</div>`}
      <div class="panel"><div class="panel-head"><h2>People</h2><div class="inline-actions">
        ${items.length ? button('invite', 'Invite someone', {}, 'primary') : ''}${button('add', 'Add person', {}, items.length ? '' : 'primary')}</div></div>
      ${table(
        [
          ['Name', (u) => html`${u.full_name}<div class="muted">${u.job_title}</div>`],
          ['Email', (u) => u.email],
          ['Roles', (u) => html`${u.roles.map(words).join(', ')}<div class="muted">${u.teams.join(', ')}</div>`],
          ['Status', (u) => html`${u.is_active ? 'active' : pill('blocked')}${u.access_ends_on ? html`<div class="muted">until ${date(u.access_ends_on)}</div>` : ''}`],
          ['Second step', (u) => pill(u.second_step ? 'on' : 'off')],
          ['Last sign-in', (u) => u.last_login_at && dateTime(u.last_login_at)],
          ['', (u) => html`<div class="inline-actions">${button('edit', 'Edit', { id: u.id })}${button('more', 'Help sign in', { id: u.id })}
            ${button('hand', 'Hand over tasks', { id: u.id })}
            ${button('active', u.is_active ? 'Suspend' : 'Restore', { id: u.id, is_active: !u.is_active })}</div>`],
        ],
        items,
      )}</div>`,
    {
      add: () => ask('Add person', [
        { name: 'full_name', label: 'Full name', required: true },
        { name: 'email', label: 'Email', type: 'email', required: true },
        { name: 'role', label: 'Role', options: roles, required: true, value: items.length ? undefined : 'founder', hint: 'You can only give a role whose permissions you hold yourself.' },
        { name: 'password', label: 'First password', type: 'password', required: true, hint: 'At least 12 characters. They can change it after signing in. An invitation is safer: they choose it themselves.' },
      ], async ({ role, ...v }) => {
        await api.post('/api/admin/users', { ...v, roles: [role] });
        toast('Account created');
        reload();
      }),
      invite: async () => {
        const { items: teams } = await api.get('/api/teams');
        ask('Invite someone', [
          { name: 'full_name', label: 'Full name', required: true },
          { name: 'email', label: 'Email', type: 'email', required: true },
          rolesField(roles),
          ...(teams.length ? [{ name: 'teams', label: 'Teams', type: 'checks', options: teams.filter((t) => t.is_active).map((t) => [t.id, t.name]) }] : []),
          { name: 'access_ends_on', label: 'Last day of access', type: 'date', hint: 'For interns, contractors and advisers.' },
        ], async (v) => {
          const { mailed, link } = await api.post('/api/admin/invitations', some(v));
          if (mailed) toast('Invitation sent');
          else handOver(link, 'Mail is not connected');
          reload();
        }, 'Invite');
      },
      edit: ({ id }) => {
        const u = find(id);
        ask('Edit person', [
          { name: 'full_name', label: 'Full name', required: true, value: u.full_name },
          { name: 'job_title', label: 'Job title', value: u.job_title, clear: true },
          rolesField(roles, u.roles),
          { name: 'skills', label: 'Good at', value: u.skills.join(', '), hint: 'Separate with commas. Tasks with the same label are offered to them first.' },
          { name: 'weekly_hours', label: 'Hours a week for tasks', whole: true, required: true, value: u.weekly_hours },
          { name: 'access_ends_on', label: 'Last day of access', type: 'date', value: u.access_ends_on, clear: true },
        ], async (v) => {
          const body = { ...some(v), skills: (v.skills ?? '').split(',').map((s) => s.trim()).filter(Boolean) };
          if (String([...v.roles].sort()) === String([...u.roles].sort())) delete body.roles;
          await api.patch(`/api/admin/users/${id}`, body);
          reload();
        });
      },
      more: ({ id }) => ask(`Help ${find(id).full_name} sign in`, [
        { name: 'what', label: 'What', required: true, options: [['reset-link', 'Make a link for a new password'],
          ...(find(id).second_step ? [['clear-second-step', 'Take off the second step, for a lost phone']] : []), ['sign-out', 'Sign them out everywhere']],
          hint: 'Make sure it is really them who asks. Call them back.' },
      ], async ({ what }) => {
        const reply = await api.post(`/api/admin/users/${id}/${what}`);
        if (reply?.link) handOver(reply.link, 'Link for a new password, for one hour');
        else toast('Done');
        reload();
      }, 'Do it'),
      hand: ({ id }) => ask(`Hand over the open tasks of ${find(id).full_name}`, [
        { name: 'to_id', label: 'To', whole: true, options: others(id), hint: 'Leave empty to put them back for everyone.' },
      ], async (v) => {
        const r = await api.post(`/api/access/people/${id}/hand-over`, v);
        toast(`${r.moved} moved${r.to_change_at_the_record ? `, ${r.to_change_at_the_record} to change at their record` : ''}${r.private ? `, ${r.private} private ones left` : ''}`);
        reload();
      }, 'Hand over'),
      active: async (v) => {
        await api.patch(`/api/admin/users/${v.id}`, { is_active: v.is_active });
        reload();
      },
    },
  );
}

async function renderJoining(host, nav) {
  const [j, { roles }, { items: teams }] = await Promise.all([api.get('/api/admin/joining'), api.get('/api/admin/users'), api.get('/api/teams')]);
  show(host, html`${nav}
    ${j.mail ? '' : html`<div class="banner info">Mail is not connected, so nobody can ask for an account themselves. You can invite people and hand them the link.</div>`}
    ${panel('Asking for an account', table([
      ['Who', (s) => html`${s.full_name}<div class="muted">${s.email}</div>`], ['What for', (s) => s.note], ['Asked', (s) => dateTime(s.asked_at)],
      ['Address', (s) => (s.state === 'waiting' ? pill('confirmed') : 'not confirmed yet')],
      ['', (s) => s.state === 'waiting' && html`<div class="inline-actions">${button('yes', 'Give an account', { id: s.id }, 'small primary')}${button('no', 'Refuse', { id: s.id })}</div>`],
    ], j.asking, 'Nobody is asking.'))}
    ${panel('Open invitations', table([
      ['Who', (i) => html`${i.full_name}<div class="muted">${i.email}</div>`], ['Roles', (i) => i.roles.map(words).join(', ')], ['Teams', (i) => i.teams.join(', ')],
      ['Invited by', (i) => i.invited_by], ['Works until', (i) => dateTime(i.expires_at)], ['', (i) => button('back', 'Take back', { id: i.id })],
    ], j.invitations, 'None. Invite someone under People.'))}`, {
    yes: ({ id }) => ask('Give an account', [
      rolesField(roles), ...(teams.length ? [{ name: 'teams', label: 'Teams', type: 'checks', options: teams.filter((t) => t.is_active).map((t) => [t.id, t.name]) }] : []),
    ], async (v) => { await api.post(`/api/admin/sign-ups/${id}/answer`, { accept: true, ...some(v) }); toast('Account given'); reload(); }, 'Give it'),
    no: async ({ id }) => {
      if (!window.confirm('Refuse this request?')) return;
      await api.post(`/api/admin/sign-ups/${id}/answer`, { accept: false });
      reload();
    },
    back: async ({ id }) => { await api.del(`/api/admin/invitations/${id}`); reload(); },
  });
}

async function renderTeams(host, nav) {
  const [{ items, areas }, all] = await Promise.all([api.get('/api/teams'), people()]);
  const find = (id) => items.find((t) => t.id === id);
  const fields = (t = {}) => [
    { name: 'name', label: 'Name', required: true, value: t.name }, { name: 'purpose', label: 'What it is for', type: 'textarea', value: t.purpose, clear: true },
    { name: 'lead_id', label: 'Lead', whole: true, options: all, value: t.lead_id, clear: true, hint: 'The lead sees and changes the tasks of the members.' },
    { name: 'members', label: 'Members', type: 'checks', options: all, value: t.members?.map((m) => m.id) },
    { name: 'takes', label: 'Takes tasks nobody has about', type: 'checks', text: true, options: areas.map((a) => [a, words(a)]), value: t.takes },
    { name: 'assigns_itself', label: 'Give these tasks to the member who fits and has room', type: 'checkbox', value: t.assigns_itself },
  ];
  show(host, html`${nav}${panel('Teams', table([
    ['Team', (t) => html`<strong>${t.name}</strong> ${t.is_active ? '' : pill('off')}<div class="muted">${t.purpose}</div>`], ['Lead', (t) => t.lead],
    ['Members', (t) => t.members.map((m) => m.full_name).join(', ')], ['Takes', (t) => html`${t.takes.map(words).join(', ')}${t.assigns_itself ? html`<div class="muted">gives them out itself</div>` : ''}`],
    ['Extra access', (t) => t.access.map((a) => a.replace('.', ': ')).join(', ')],
    ['', (t) => html`<div class="inline-actions">${button('edit', 'Edit', { id: t.id })}${button('active', t.is_active ? 'Close' : 'Open again', { id: t.id })}</div>`],
  ], items, 'No teams yet.'), button('add', 'New team', {}, 'primary'))}`, {
    add: () => ask('New team', fields(), async (v) => { await api.post('/api/teams', v); reload(); }, 'Add'),
    edit: ({ id }) => ask('Edit team', fields(find(id)), async ({ members, ...v }) => {
      const url = `/api/teams/${id}`;
      const held = find(id).members.map((m) => m.id);
      await api.patch(url, v);
      for (const m of members.filter((x) => !held.includes(x))) await api.put(`${url}/members/${m}`);
      for (const m of held.filter((x) => !members.includes(x) && x !== v.lead_id)) await api.del(`${url}/members/${m}`);
      reload();
    }),
    active: async ({ id }) => { await api.patch(`/api/teams/${id}`, { is_active: !find(id).is_active }); reload(); },
  });
}

const SHORT = { view: 'V', work: 'W', approve: 'A' };

async function renderAccess(host, nav) {
  const [matrix, { items: grants }, { items: teams }] = await Promise.all([api.get('/api/access/matrix'), api.get('/api/access/grants'), api.get('/api/teams')]);
  const names = Object.fromEntries(matrix.people.map((p) => [p.id, p.name]));
  const teamNames = Object.fromEntries(teams.map((t) => [t.id, t.name]));
  const grid = (rows, name) => table([['', name], ...matrix.modules.map((m) => [words(m), (r) => r.modules[m].map((l) => SHORT[l]).join(' '), 'nowrap'])], rows);
  const asked = grants.filter((g) => g.stage === 'asked');
  const what = (g) => g.permission.replace('.', ': ');
  const permissions = matrix.modules.flatMap((m) => ['read', 'write', 'approve'].map((a) => `${m}.${a}`));
  show(host, html`${nav}
    ${asked.length ? panel('Asked for', table([
      ['Who', (g) => names[g.user_id]], ['What', what], ['Why', (g) => g.reason], ['Until', (g) => g.ends_on],
      ['', (g) => html`<div class="inline-actions">${button('yes', 'Give it', { id: g.id }, 'small primary')}${button('no', 'Refuse', { id: g.id })}</div>`],
    ], asked)) : ''}
    ${panel('Extra access in force', html`<p class="muted">What people and teams may do beyond their roles.</p>${table([
      ['Who', (g) => names[g.user_id] ?? `Team ${teamNames[g.team_id]}`], ['What', what], ['Why', (g) => g.reason], ['Until', (g) => g.ends_on ?? 'no end'],
      ['Given by', (g) => g.decided_by], ['', (g) => button('end', 'End it', { id: g.id })],
    ], grants.filter((g) => g.stage === 'active'), 'None.')}`, button('give', 'Give access', {}, 'primary'))}
    <div class="crowd">${panel('Who can do what', html`<p class="muted">V: may view. W: may work on it. A: may approve.</p>
      ${grid(matrix.people, (p) => html`<strong>${p.name}</strong><div class="muted">${p.roles.map(words).join(', ')}</div>${p.extra.map((e) => html`<div class="muted">+ ${e}</div>`)}`)}`)}
    ${panel('What each role holds', grid(matrix.roles, (r) => words(r.role)))}</div>`, {
    yes: ({ id }) => ask('Give this access', [{ name: 'ends_on', label: 'Until', type: 'date', value: grants.find((g) => g.id === id).ends_on, hint: 'Leave empty for what they asked.' }],
      async (v) => { await api.post(`/api/access/grants/${id}/answer`, { accept: true, ...v }); reload(); }, 'Give it'),
    no: ({ id }) => ask('Refuse', [{ name: 'reason', label: 'Reason', type: 'textarea', required: true }],
      async (v) => { await api.post(`/api/access/grants/${id}/answer`, { accept: false, ...v }); reload(); }, 'Refuse'),
    end: ({ id }) => ask('End this access', [{ name: 'reason', label: 'Reason', type: 'textarea', required: true }],
      async (v) => { await api.post(`/api/access/grants/${id}/end`, v); reload(); }, 'End it'),
    give: () => ask('Give access', [
      { name: 'who', label: 'To', required: true, options: [...matrix.people.map((p) => [`user_id ${p.id}`, p.name]), ...teams.filter((t) => t.is_active).map((t) => [`team_id ${t.id}`, `Team ${t.name}`])] },
      { name: 'permission', label: 'What', required: true, options: permissions.map((p) => [p, p.replace('.', ': ')]) },
      { name: 'reason', label: 'Reason', type: 'textarea', required: true },
      { name: 'ends_on', label: 'Until', type: 'date', hint: 'It ends by itself on that day. Better than none.' },
    ], async ({ who, ...v }) => {
      const [key, id] = who.split(' ');
      await api.post('/api/access/grants', { ...v, [key]: Number(id) });
      reload();
    }, 'Give it'),
  });
}

async function renderSecurity(host, nav) {
  const s = await api.get('/api/admin/security');
  const p = s.policy;
  const WHO = [['nobody', 'nobody has to'], ['approvers', 'everyone who can approve something'], ['everyone', 'everyone']];
  show(host, html`${nav}
    ${panel('Sign-in rules', facts([
      ['People may ask for an account', p.sign_up ? 'yes, an administrator decides' : 'no, by invitation only'],
      ['Only with addresses at', p.domains.join(', ')], ['Second sign-in step', Object.fromEntries(WHO)[p.second_step]],
      ['Signed out after', `${p.session_hours} hours, or ${p.idle_minutes} minutes without use`],
    ]), button('set', 'Change', {}, 'primary'))}
    ${panel('Is the platform safe', table([
      ['Check', (c) => html`${c.name}${c.why ? html`<div class="muted">${c.why}</div>` : ''}`],
      ['Result', (c) => (c.ok ? pill('yes') : pill('no'))],
    ], s.checks))}
    ${panel('How well accounts are protected', html`<p>${String(s.failed_today)} failed sign-ins in the last day.${s.locked.length ? ` Locked for a while: ${s.locked.join(', ')}.` : ''}</p>
      <p>${String(s.with_second_step)} of ${String(s.people)} people use a second sign-in step.</p>
      ${s.approvers_without.length ? html`<div class="banner warn">These can approve things with a password alone: ${s.approvers_without.join(', ')}</div>` : ''}`)}
    ${panel('Recent sign-ins', table([
      ['When', (e) => dateTime(e.at)], ['Who', (e) => e.email], ['What', (e) => words(e.kind)], ['Result', (e) => pill(e.ok ? 'succeeded' : 'failed')], ['Address', (e) => e.address],
    ], s.events))}`, {
    set: () => ask('Sign-in rules', [
      { name: 'sign_up', label: 'People may ask for an account', type: 'checkbox', value: p.sign_up },
      { name: 'domains', label: 'Only with addresses at', value: p.domains.join(', '), hint: 'For example yourcompany.com. Empty allows any address.' },
      { name: 'second_step', label: 'Who must use a second step', required: true, value: p.second_step, options: WHO, hint: 'They have to set it up at once. You too, if it covers you.' },
      { name: 'session_hours', label: 'Signed out after this many hours', whole: true, required: true, value: p.session_hours },
      { name: 'idle_minutes', label: 'Or after this many minutes without use', whole: true, required: true, value: p.idle_minutes },
    ], async (v) => {
      await api.put('/api/admin/security', { ...v, domains: (v.domains ?? '').split(',').map((d) => d.trim()).filter(Boolean) });
      reload();
    }),
  });
}

async function renderPolicies(host, nav) {
  const { items, actions, default: fallback } = await api.get('/api/admin/policies');
  show(
    host,
    html`${nav}<div class="panel"><div class="panel-head"><h2>Approval rules</h2>
      ${button('set', 'Set a rule', {}, 'primary')}</div>
      <p class="muted">Without a rule: ${fallback}</p>
      ${table(
        [
          ['Action', (p) => p.action],
          ['From amount', (p) => money(p.min_amount), 'num'],
          ['Approvers', (p) => String(p.approvals_required), 'num'],
          ['May approve own request', (p) => (p.allow_self_approval ? 'yes' : 'no')],
          ['Set by', (p) => p.updated_by],
        ],
        items,
        'No rules set.',
      )}</div>`,
    {
      set: () => ask('Approval rule', [
        { name: 'action', label: 'Action', options: actions.map((a) => [a, a]), required: true },
        { name: 'min_amount', label: 'Applies from amount', value: '0', required: true },
        { name: 'approvals_required', label: 'Approvers needed', type: 'number', value: 1, whole: true, required: true },
        { name: 'allow_self_approval', label: 'The person asking may also approve', type: 'checkbox' },
      ], async (v) => {
        await api.put('/api/admin/policies', v);
        reload();
      }),
    },
  );
}

async function renderAudit(host, nav) {
  const { items, total } = await api.get('/api/admin/audit', { limit: 200 });
  show(
    host,
    html`${nav}<div class="panel"><h2>Audit trail</h2>
      <p class="muted">Latest ${String(items.length)} of ${String(total)}. Entries cannot be edited or deleted.</p>
      ${table(
        [
          ['When', (e) => dateTime(e.occurred_at)],
          ['Who', (e) => html`${e.actor} ${e.actor_verified ? '' : pill('unverified')}`],
          ['What', (e) => e.action],
          ['Record', (e) => `${words(e.entity_type)} ${e.entity_id}`],
          ['Details', (e) => html`<code class="wrap">${e.reason ?? (e.changes ? JSON.stringify(e.changes).slice(0, 300) : '')}</code>`],
        ],
        items,
      )}</div>`,
  );
}
