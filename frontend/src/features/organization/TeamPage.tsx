import { useQuery } from '@tanstack/react-query';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate } from '@/lib/api';

export function TeamPage() {
  const teamsQ = useQuery({ queryKey: ['teams'], queryFn: () => api.get<any>('/api/teams') });
  const awayQ = useQuery({ queryKey: ['tasks-away'], queryFn: () => api.get<any>('/api/tasks/away') });

  const teams = Array.isArray(teamsQ.data) ? teamsQ.data : (teamsQ.data?.teams ?? teamsQ.data?.items ?? []);
  const away = Array.isArray(awayQ.data) ? awayQ.data : (awayQ.data?.away ?? awayQ.data?.items ?? []);

  return (
    <div className="space-y-6">
      <PageHeader title="Teams" description="Active internal teams, ownership areas, and planned leave." />

      <DataTable
        rows={teams}
        loading={teamsQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        emptyTitle="No teams configured"
        columns={[
          { key: 'name', header: 'Team', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
          { key: 'purpose', header: 'Purpose', render: (r) => r.purpose ?? '—' },
          { key: 'lead', header: 'Lead', render: (r) => r.lead_name ?? r.lead?.full_name ?? '—' },
          { key: 'members', header: 'Members', align: 'right', render: (r) => (r.members ?? []).length },
          { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active !== false ? 'active' : 'disabled'} /> },
        ]}
      />

      <Panel title="Planned time away">
        <DataTable
          rows={away}
          loading={awayQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          searchable={false}
          emptyTitle="No one is currently scheduled away"
          columns={[
            { key: 'person', header: 'Person', render: (r) => r.full_name ?? r.user_name ?? '—' },
            { key: 'starts_on', header: 'From', render: (r) => formatDate(r.starts_on) },
            { key: 'ends_on', header: 'Until', render: (r) => formatDate(r.ends_on) },
          ]}
        />
      </Panel>
    </div>
  );
}
