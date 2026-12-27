import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate } from '@/lib/api';

export function CompliancePage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'register' | 'calendar'>('register');
  const [createOpen, setCreateOpen] = useState(false);

  const itemsQ = useQuery({
    queryKey: ['compliance-items'],
    queryFn: () => api.get<any>('/api/compliance/items'),
    enabled: tab === 'register',
  });
  const calQ = useQuery({
    queryKey: ['compliance-calendar'],
    queryFn: () => api.get<any>('/api/compliance/calendar'),
    enabled: tab === 'calendar',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Compliance"
        description="Statutory obligations, filing calendar, evidence handoff packs, and applicability reviews."
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={async () => {
                await api.post('/api/compliance/starter', {});
                toast.success('Common starter obligations added');
                void qc.invalidateQueries({ queryKey: ['compliance-items'] });
              }}
            >
              Add starter pack
            </Button>
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
              New obligation
            </Button>
          </>
        }
        tabs={[
          { id: 'register', label: 'Register' },
          { id: 'calendar', label: 'Filing calendar' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'register' ? (
        <DataTable
          rows={unwrap(itemsQ.data, 'items')}
          loading={itemsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No compliance obligations tracked"
          columns={[
            { key: 'requirement', header: 'Requirement', sortable: true, render: (r) => <span className="font-medium">{r.requirement}</span> },
            { key: 'category', header: 'Category', render: (r) => r.category ?? '—' },
            { key: 'jurisdiction', header: 'Jurisdiction', render: (r) => r.jurisdiction ?? '—' },
            { key: 'applicability', header: 'Applicability', render: (r) => <StatusBadge status={r.applicability ?? 'pending'} /> },
            { key: 'next_due', header: 'Next due', render: (r) => formatDate(r.next_due_on ?? r.renews_on) },
          ]}
        />
      ) : null}

      {tab === 'calendar' ? (
        <DataTable
          rows={unwrap(calQ.data, 'filings')}
          loading={calQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No upcoming filings"
          columns={[
            { key: 'due_on', header: 'Due date', sortable: true, render: (r) => <span className="tabular-nums font-medium">{formatDate(r.due_on)}</span> },
            { key: 'requirement', header: 'Obligation', render: (r) => r.requirement ?? r.title ?? '—' },
            { key: 'period', header: 'Period', render: (r) => r.period ?? '—' },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'pending'} /> },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New compliance obligation"
        submitLabel="Add obligation"
        fields={[
          { name: 'requirement', label: 'Requirement', required: true },
          { name: 'category', label: 'Category', defaultValue: 'corporate', span: 1 },
          { name: 'jurisdiction', label: 'Jurisdiction', defaultValue: 'India', span: 1 },
          { name: 'authority', label: 'Authority', placeholder: 'MCA / DGCA / GSTN', span: 1 },
          { name: 'notice_days', label: 'Notice days', type: 'number', defaultValue: 14, span: 1 },
          { name: 'details', label: 'Details', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/compliance/items', { ...vals, notice_days: Number(vals.notice_days || 14) });
          toast.success('Obligation added');
          void qc.invalidateQueries({ queryKey: ['compliance-items'] });
        }}
      />
    </div>
  );
}
