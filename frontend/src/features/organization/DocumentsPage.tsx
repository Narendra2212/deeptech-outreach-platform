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

export function DocumentsPage() {
  const qc = useQueryClient();
  const [createOpen, setCreateOpen] = useState(false);

  const docsQ = useQuery({
    queryKey: ['documents'],
    queryFn: () => api.get<any>('/api/documents'),
  });

  const rows = Array.isArray(docsQ.data) ? docsQ.data : (docsQ.data?.documents ?? docsQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Company documents"
        description="Contracts, IP filings, policies, expiry reminders, and controlled versions."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            Add document
          </Button>
        }
      />

      <DataTable
        rows={rows}
        loading={docsQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        emptyTitle="No company documents yet"
        columns={[
          { key: 'title', header: 'Title', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
          { key: 'kind', header: 'Kind', render: (r) => r.kind ?? '—' },
          { key: 'party', header: 'Counterparty', render: (r) => r.party ?? '—' },
          { key: 'expires_on', header: 'Expires', render: (r) => formatDate(r.expires_on) },
          { key: 'access', header: 'Access', render: (r) => <StatusBadge status={r.access ?? 'internal'} tone="neutral" /> },
        ]}
      />

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Register company document"
        submitLabel="Save document"
        fields={[
          { name: 'title', label: 'Document title', required: true },
          {
            name: 'kind',
            label: 'Kind',
            type: 'select',
            defaultValue: 'contract',
            options: [
              'contract',
              'policy',
              'licence',
              'intellectual_property',
              'company_paper',
              'other',
            ],
            span: 1,
          },
          {
            name: 'access',
            label: 'Access level',
            type: 'select',
            defaultValue: 'company',
            options: ['company', 'confidential'],
            span: 1,
          },
          { name: 'party', label: 'Counterparty', span: 1 },
          { name: 'expires_on', label: 'Expiry date', type: 'date', span: 1 },
          { name: 'summary', label: 'Summary', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/documents', { ...vals, remind_days: 30 });
          toast.success('Document registered');
          void qc.invalidateQueries({ queryKey: ['documents'] });
        }}
      />
    </div>
  );
}
