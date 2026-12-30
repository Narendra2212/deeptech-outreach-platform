import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, Plus } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate } from '@/lib/api';

export function MarketingPage() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [tab, setTab] = useState<'briefs' | 'calendar' | 'plans' | 'results'>('briefs');
  const [createOpen, setCreateOpen] = useState(false);

  const briefsQ = useQuery({
    queryKey: ['marketing-briefs'],
    queryFn: () => api.get<any>('/api/marketing/briefs'),
    enabled: tab === 'briefs',
  });
  const calQ = useQuery({
    queryKey: ['marketing-calendar'],
    queryFn: () => api.get<any>('/api/marketing/calendar'),
    enabled: tab === 'calendar',
  });
  const plansQ = useQuery({
    queryKey: ['marketing-plans'],
    queryFn: () => api.get<any>('/api/marketing/plans'),
    enabled: tab === 'plans',
  });
  const summaryQ = useQuery({
    queryKey: ['marketing-summary'],
    queryFn: () => api.get<any>('/api/marketing/summary'),
    enabled: tab === 'results',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Marketing"
        description="Content briefs, editorial calendar, recurring plans, and human-approved publishing."
        actions={
          <>
            <Button variant="secondary" size="sm" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => navigate('/studio')}>
              Open Content studio
            </Button>
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
              New brief
            </Button>
          </>
        }
        tabs={[
          { id: 'briefs', label: 'Briefs' },
          { id: 'calendar', label: 'Calendar' },
          { id: 'plans', label: 'Plans' },
          { id: 'results', label: 'Results' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'briefs' ? (
        <DataTable
          rows={unwrap(briefsQ.data, 'briefs')}
          loading={briefsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No marketing briefs yet"
          columns={[
            { key: 'topic', header: 'Topic', sortable: true, render: (r) => <span className="font-medium">{r.topic}</span> },
            { key: 'angle', header: 'Angle', render: (r) => r.angle ?? '—' },
            { key: 'channels', header: 'Channels', render: (r) => (r.channels ?? []).join(', ') || '—' },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'draft'} /> },
          ]}
        />
      ) : null}

      {tab === 'calendar' ? (
        <DataTable
          rows={unwrap(calQ.data, 'outputs')}
          loading={calQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="Nothing scheduled on the editorial calendar"
          columns={[
            { key: 'planned_on', header: 'Date', render: (r) => formatDate(r.planned_on) },
            { key: 'title', header: 'Title', render: (r) => <span className="font-medium">{r.title ?? r.topic}</span> },
            { key: 'channel', header: 'Channel', render: (r) => r.channel ?? '—' },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'draft'} /> },
          ]}
        />
      ) : null}

      {tab === 'plans' ? (
        <DataTable
          rows={unwrap(plansQ.data, 'plans')}
          loading={plansQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No recurring content plans"
          columns={[
            { key: 'name', header: 'Plan', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'every_days', header: 'Cadence', render: (r) => (r.every_days ? `Every ${r.every_days} days` : '—') },
            { key: 'next_on', header: 'Next run', render: (r) => formatDate(r.next_on) },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active ? 'active' : 'paused'} /> },
          ]}
        />
      ) : null}

      {tab === 'results' ? (
        <DataTable
          rows={unwrap(summaryQ.data, 'channels')}
          loading={summaryQ.isLoading}
          rowKey={(r, i) => r.channel ?? r.id ?? i}
          emptyTitle="No published results recorded yet"
          columns={[
            { key: 'label', header: 'Channel', render: (r) => <span className="font-medium">{r.label ?? r.title ?? r.channel ?? '—'}</span> },
            { key: 'views', header: 'Views', align: 'right', render: (r) => r.views ?? 0 },
            { key: 'reactions', header: 'Reactions', align: 'right', render: (r) => r.reactions ?? 0 },
            { key: 'clicks', header: 'Clicks', align: 'right', render: (r) => r.clicks ?? 0 },
            { key: 'enquiries', header: 'Enquiries', align: 'right', render: (r) => r.enquiries ?? 0 },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New marketing brief"
        submitLabel="Create brief"
        fields={[
          { name: 'topic', label: 'Topic', required: true },
          {
            name: 'angle',
            label: 'Angle',
            type: 'select',
            defaultValue: 'educational',
            options: ['educational', 'problem', 'how_it_works', 'comparison', 'myth', 'founder', 'product', 'news'],
            span: 1,
          },
          {
            name: 'theme',
            label: 'Theme',
            type: 'select',
            defaultValue: 'signal',
            options: ['signal', 'midnight', 'clean', 'sunset'],
            span: 1,
          },
          { name: 'audience', label: 'Audience' },
          { name: 'message', label: 'Core message', type: 'textarea' },
          { name: 'call_to_action', label: 'Call to action' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/marketing/briefs', {
            ...vals,
            points: [],
            formats: ['post'],
            channels: ['linkedin'],
          });
          toast.success('Brief created');
          void qc.invalidateQueries({ queryKey: ['marketing-briefs'] });
        }}
      />
    </div>
  );
}
