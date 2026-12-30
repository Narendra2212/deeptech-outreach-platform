import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';

type AdminTab = 'people' | 'joining' | 'teams' | 'access' | 'approvals' | 'audit';

export function AdminPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<AdminTab>('people');
  const [inviteOpen, setInviteOpen] = useState(false);

  const usersQ = useQuery({ queryKey: ['admin-users'], queryFn: () => api.get<any>('/api/admin/users'), enabled: tab === 'people' });
  const joiningQ = useQuery({ queryKey: ['admin-joining'], queryFn: () => api.get<any>('/api/admin/joining'), enabled: tab === 'joining' });
  const teamsQ = useQuery({ queryKey: ['admin-teams'], queryFn: () => api.get<any>('/api/teams'), enabled: tab === 'teams' });
  const grantsQ = useQuery({ queryKey: ['admin-grants'], queryFn: () => api.get<any>('/api/access/grants'), enabled: tab === 'access' });
  const policiesQ = useQuery({ queryKey: ['admin-policies'], queryFn: () => api.get<any>('/api/admin/policies'), enabled: tab === 'approvals' });
  const auditQ = useQuery({ queryKey: ['admin-audit'], queryFn: () => api.get<any>('/api/admin/audit', { limit: 200 }), enabled: tab === 'audit' });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Admin"
        description="User accounts, invitations, teams, RBAC grants, approval policies, and audit logs."
        actions={
          tab === 'people' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setInviteOpen(true)}>
              Invite user
            </Button>
          ) : null
        }
        tabs={[
          { id: 'people', label: 'People' },
          { id: 'joining', label: 'Joining & Invites' },
          { id: 'teams', label: 'Teams' },
          { id: 'access', label: 'Access grants' },
          { id: 'approvals', label: 'Approval policies' },
          { id: 'audit', label: 'Audit log' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as AdminTab)}
      />

      {tab === 'people' ? (
        <DataTable
          rows={unwrap(usersQ.data, 'users')}
          loading={usersQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No users found"
          columns={[
            { key: 'full_name', header: 'Name', sortable: true, render: (r) => <span className="font-medium">{r.full_name ?? r.name}</span> },
            { key: 'email', header: 'Email', render: (r) => <span className="font-mono text-xs">{r.email}</span> },
            { key: 'roles', header: 'Roles', render: (r) => (r.roles ?? []).join(', ') || '—' },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active !== false ? 'active' : 'disabled'} /> },
          ]}
        />
      ) : null}

      {tab === 'joining' ? (
        <DataTable
          rows={[
            ...unwrap(joiningQ.data, 'invitations').map((r: any) => ({ ...r, _kind: 'invitation' })),
            ...unwrap(joiningQ.data, 'asking').map((r: any) => ({ ...r, _kind: 'sign-up request' })),
          ]}
          loading={joiningQ.isLoading}
          rowKey={(r, i) => `${r._kind}-${r.id ?? i}`}
          emptyTitle="No pending invitations or sign-ups"
          columns={[
            { key: 'full_name', header: 'Name', render: (r) => r.full_name ?? '—' },
            { key: 'email', header: 'Email', render: (r) => <span className="font-mono text-xs">{r.email}</span> },
            { key: '_kind', header: 'Type', render: (r) => <StatusBadge status={r._kind} tone="neutral" /> },
            { key: 'expires_at', header: 'Expires / Sent', render: (r) => formatDateTime(r.expires_at ?? r.created_at) },
          ]}
        />
      ) : null}

      {tab === 'teams' ? (
        <DataTable
          rows={unwrap(teamsQ.data, 'teams')}
          loading={teamsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No teams configured"
          columns={[
            { key: 'name', header: 'Team', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'purpose', header: 'Purpose', render: (r) => r.purpose ?? '—' },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active !== false ? 'active' : 'disabled'} /> },
          ]}
        />
      ) : null}

      {tab === 'access' ? (
        <DataTable
          rows={unwrap(grantsQ.data, 'grants')}
          loading={grantsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No extra access grants"
          columns={[
            { key: 'who', header: 'Recipient', render: (r) => r.user_name ?? r.team_name ?? '—' },
            { key: 'permission', header: 'Permission', render: (r) => <span className="font-mono text-xs">{r.permission}</span> },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'active'} /> },
          ]}
        />
      ) : null}

      {tab === 'approvals' ? (
        <DataTable
          rows={unwrap(policiesQ.data, 'policies')}
          loading={policiesQ.isLoading}
          rowKey={(r, i) => r.action ?? i}
          emptyTitle="No approval policies"
          columns={[
            { key: 'action', header: 'Action', render: (r) => <span className="font-mono text-xs font-medium">{r.action}</span> },
            { key: 'approvals_required', header: 'Approvals', align: 'right', render: (r) => r.approvals_required ?? 1 },
            { key: 'allow_self_approval', header: 'Self-approve', render: (r) => <StatusBadge status={r.allow_self_approval ? 'allowed' : 'blocked'} /> },
          ]}
        />
      ) : null}

      {tab === 'audit' ? (
        <DataTable
          rows={unwrap(auditQ.data, 'events')}
          loading={auditQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No audit events yet"
          columns={[
            { key: 'at', header: 'Time', render: (r) => <span className="text-xs tabular-nums">{formatDateTime(r.occurred_at ?? r.created_at ?? r.at)}</span> },
            { key: 'actor', header: 'Actor', render: (r) => r.actor ?? r.user_name ?? '—' },
            { key: 'action', header: 'Action', render: (r) => <span className="font-mono text-xs">{r.action}</span> },
            {
              key: 'summary',
              header: 'Details',
              render: (r) => (
                <span className="text-xs text-[var(--muted)]">
                  {r.reason ?? r.summary ?? (r.entity_type ? `${r.entity_type} #${r.entity_id ?? ''}`.trim() : r.target ?? '—')}
                </span>
              ),
            },
          ]}
        />
      ) : null}

      <FormDrawer
        open={inviteOpen}
        onClose={() => setInviteOpen(false)}
        title="Invite team member"
        submitLabel="Send invitation"
        fields={[
          { name: 'full_name', label: 'Full name', required: true },
          { name: 'email', label: 'Work email', type: 'email', required: true },
          { name: 'role', label: 'Role', type: 'select', defaultValue: 'member', options: ['founder', 'admin', 'finance', 'sales', 'member'], span: 1 },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/admin/invitations', {
            full_name: vals.full_name,
            email: vals.email,
            roles: [vals.role || 'member'],
          });
          toast.success('Invitation created');
          void qc.invalidateQueries({ queryKey: ['admin-joining'] });
        }}
      />
    </div>
  );
}
