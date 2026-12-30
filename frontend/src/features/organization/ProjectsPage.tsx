import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate } from '@/lib/api';

export function ProjectsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'projects' | 'milestones'>('projects');
  const [createOpen, setCreateOpen] = useState(false);

  const projectsQ = useQuery({
    queryKey: ['projects'],
    queryFn: () => api.get<any>('/api/projects'),
  });
  const milestonesQ = useQuery({
    queryKey: ['projects-milestones'],
    queryFn: () => api.get<any>('/api/projects/milestones', { within_days: 60 }),
    enabled: tab === 'milestones',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Projects"
        description="Engineering programs, grant-linked milestones, timelines, and delivery proofs."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            New project
          </Button>
        }
        tabs={[
          { id: 'projects', label: 'Projects' },
          { id: 'milestones', label: 'Milestones (60 days)' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'projects' ? (
        <DataTable
          rows={unwrap(projectsQ.data, 'projects')}
          loading={projectsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No projects yet"
          columns={[
            { key: 'name', header: 'Project', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'kind', header: 'Kind', render: (r) => <StatusBadge status={r.kind ?? 'engineering'} tone="neutral" /> },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'active'} /> },
            { key: 'target_on', header: 'Target date', render: (r) => formatDate(r.target_on) },
          ]}
        />
      ) : null}

      {tab === 'milestones' ? (
        <DataTable
          rows={unwrap(milestonesQ.data, 'milestones')}
          loading={milestonesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No milestones due in the next 60 days"
          columns={[
            { key: 'title', header: 'Milestone', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'project_name', header: 'Project', render: (r) => r.project_name ?? '—' },
            { key: 'due_on', header: 'Due', sortable: true, render: (r) => formatDate(r.due_on) },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New project"
        submitLabel="Create project"
        fields={[
          { name: 'name', label: 'Project name', required: true },
          {
            name: 'kind',
            label: 'Kind',
            type: 'select',
            defaultValue: 'prototype',
            options: ['prototype', 'grant', 'pilot', 'fundraising', 'sales', 'marketing', 'event', 'company', 'other'],
            span: 1,
          },
          { name: 'currency', label: 'Currency', defaultValue: 'INR', span: 1 },
          { name: 'starts_on', label: 'Starts on', type: 'date', span: 1 },
          { name: 'target_on', label: 'Target completion', type: 'date', span: 1 },
          { name: 'summary', label: 'Summary', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/projects', vals);
          toast.success('Project created');
          void qc.invalidateQueries({ queryKey: ['projects'] });
        }}
      />
    </div>
  );
}
