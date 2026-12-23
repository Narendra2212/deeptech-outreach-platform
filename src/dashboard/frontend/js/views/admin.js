/* Administration: people, approval rules and the audit trail. */

import { api, dateTime, money } from '../api.js';
import { toast } from '../app.js';
import { ask, button, html, pill, reload, show, subtabs, table, words } from '../ui.js';

export async function renderAdmin(host, [tab = 'people'] = []) {
  const nav = html`<h1>Administration</h1>${subtabs('admin', ['people', 'approvals', 'audit'], tab)}`;
  await { people: renderPeople, approvals: renderPolicies, audit: renderAudit }[tab](host, nav);
}

async function renderPeople(host, nav) {
  const { items, roles } = await api.get('/api/admin/users');
  const roleField = (value) => ({
    name: 'role', label: 'Role', options: roles, required: true, value,
    hint: 'You can only give a role whose permissions you hold yourself.',
  });
  show(
    host,
    html`${nav}
      ${items.length ? '' : html`<div class="banner info">Nobody has an account yet. Create the
        founder first, then sign in as that person.</div>`}
      <div class="panel"><div class="panel-head"><h2>People</h2>${button('add', 'Add person', {}, 'primary')}</div>
      ${table(
        [
          ['Name', (u) => u.full_name],
          ['Email', (u) => u.email],
          ['Roles', (u) => u.roles.map(words).join(', ')],
          ['Status', (u) => (u.is_active ? 'active' : pill('blocked'))],
          ['Last sign-in', (u) => u.last_login_at && dateTime(u.last_login_at)],
          ['', (u) => html`<div class="inline-actions">${button('role', 'Change role', { id: u.id, role: u.roles[0] })}
            ${button('active', u.is_active ? 'Suspend' : 'Restore', { id: u.id, is_active: !u.is_active })}</div>`],
        ],
        items,
      )}</div>`,
    {
      add: () => ask('Add person', [
        { name: 'full_name', label: 'Full name', required: true },
        { name: 'email', label: 'Email', type: 'email', required: true },
        roleField(items.length ? undefined : 'founder'),
        { name: 'password', label: 'First password', type: 'password', required: true, hint: 'At least 12 characters. They can change it after signing in.' },
      ], async ({ role, ...v }) => {
        await api.post('/api/admin/users', { ...v, roles: [role] });
        toast('Account created');
        reload();
      }),
      role: ({ id, role }) => ask('Change role', [roleField(role)], async (v) => {
        await api.patch(`/api/admin/users/${id}`, { roles: [v.role] });
        reload();
      }),
      active: async (v) => {
        await api.patch(`/api/admin/users/${v.id}`, { is_active: v.is_active });
        reload();
      },
    },
  );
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
