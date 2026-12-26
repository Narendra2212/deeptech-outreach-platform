import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, RefreshCw, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatMoney } from '@/lib/api';

export function GrantsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'found' | 'applications' | 'sources'>('found');
  const [createOpen, setCreateOpen] = useState(false);

  const foundQ = useQuery({
    queryKey: ['grants-found'],
    queryFn: () => api.get<any>('/api/grants/found', { limit: 200, order: 'relevance' }),
    enabled: tab === 'found',
  });
  const appsQ = useQuery({
    queryKey: ['grants-apps'],
    queryFn: () => api.get<any>('/api/grants/applications'),
    enabled: tab === 'applications',
  });
  const sourcesQ = useQuery({
    queryKey: ['grants-sources'],
    queryFn: () => api.get<any>('/api/grants/sources'),
    enabled: tab === 'sources',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Grants"
        description="Discover non-dilutive DeepTech grants, verify eligibility rules, and manage applications."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            Add grant application
          </Button>
        }
        tabs={[
          { id: 'found', label: 'Found programmes' },
          { id: 'applications', label: 'Applications' },
          { id: 'sources', label: 'Sources' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'found' ? (
        <DataTable
          rows={unwrap(foundQ.data, 'opportunities')}
          loading={foundQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No grant programmes discovered yet"
          columns={[
            { key: 'name', header: 'Programme', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'funder', header: 'Funder', render: (r) => r.funder ?? '—' },
            { key: 'amount_max', header: 'Max funding', align: 'right', render: (r) => formatMoney(r.amount_max, r.currency ?? '') },
            { key: 'closes_on', header: 'Closes', render: (r) => (r.is_rolling ? 'Rolling' : formatDate(r.closes_on)) },
            { key: 'status', header: 'Eligibility', render: (r) => <StatusBadge status={r.eligibility ?? r.status ?? 'discovered'} /> },
            {
              key: 'apply',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={async () => {
                    await api.post('/api/grants/applications', { opportunity_id: r.id });
                    toast.success('Application started');
                    setTab('applications');
                    void qc.invalidateQueries({ queryKey: ['grants-apps'] });
                  }}
                >
                  Start application
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'applications' ? (
        <DataTable
          rows={unwrap(appsQ.data, 'applications')}
          loading={appsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No grant applications yet"
          columns={[
            { key: 'programme', header: 'Programme', sortable: true, render: (r) => <span className="font-medium">{r.programme ?? r.name}</span> },
            { key: 'funder', header: 'Funder', render: (r) => r.funder ?? '—' },
            { key: 'amount_requested', header: 'Requested', align: 'right', render: (r) => formatMoney(r.amount_requested) },
            { key: 'closes_on', header: 'Deadline', render: (r) => formatDate(r.closes_on) },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'draft'} /> },
            {
              key: 'ai',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Sparkles className="h-3 w-3" />}
                  onClick={async () => {
                    await api.post(`/api/grants/applications/${r.id}/write`, {});
                    toast.success('AI draft started');
                  }}
                >
                  AI draft
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'sources' ? (
        <DataTable
          rows={unwrap(sourcesQ.data, 'sources')}
          loading={sourcesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No grant sources configured"
          columns={[
            { key: 'name', header: 'Source', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'url', header: 'URL', render: (r) => <span className="font-mono text-xs text-[var(--muted)]">{r.url}</span> },
            { key: 'country', header: 'Country', render: (r) => r.country ?? '—' },
            { key: 'is_enabled', header: 'Status', render: (r) => <StatusBadge status={r.is_enabled ? 'enabled' : 'disabled'} /> },
            {
              key: 'read',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<RefreshCw className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    await api.post(`/api/grants/sources/${r.id}/read`, {});
                    toast.success('Source scan started');
                  }}
                >
                  Scan now
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New grant application"
        submitLabel="Create application"
        fields={[
          { name: 'programme', label: 'Programme name', required: true },
          { name: 'funder', label: 'Funder / Agency', required: true, span: 1 },
          { name: 'amount_requested', label: 'Amount requested', span: 1 },
          { name: 'source_url', label: 'Guidelines URL', required: true },
          { name: 'closes_on', label: 'Deadline', type: 'date', span: 1 },
          { name: 'project', label: 'Project summary', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/grants/applications', vals);
          toast.success('Grant application created');
          void qc.invalidateQueries({ queryKey: ['grants-apps'] });
          setTab('applications');
        }}
      />
    </div>
  );
}
