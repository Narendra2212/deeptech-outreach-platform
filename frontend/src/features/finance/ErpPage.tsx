import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatMoney } from '@/lib/api';

const DOCTYPES = ['Sales Order', 'Sales Invoice', 'Purchase Order', 'Purchase Invoice'];

export function ErpPage() {
  const [doctype, setDoctype] = useState(DOCTYPES[0]);

  const statusQ = useQuery({
    queryKey: ['erp-status'],
    queryFn: () => api.get<any>('/api/erp/status'),
  });

  const docsQ = useQuery({
    queryKey: ['erp-docs', doctype],
    queryFn: () => api.get<any>(`/api/erp/documents/${encodeURIComponent(doctype)}`),
    enabled: Boolean(statusQ.data?.connected),
  });

  const rows = Array.isArray(docsQ.data) ? docsQ.data : (docsQ.data?.documents ?? docsQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="ERP Operations"
        description="REST bridge to the isolated ERPNext accounting and supply-chain stack."
        tabs={statusQ.data?.connected ? DOCTYPES.map((d) => ({ id: d, label: d })) : undefined}
        activeTab={doctype}
        onTabChange={setDoctype}
      />

      {!statusQ.data?.connected ? (
        <Panel title="ERPNext connection status">
          <div className="flex items-center gap-3">
            <StatusBadge status={statusQ.isLoading ? 'checking' : 'disconnected'} tone="warn" />
            <span className="text-sm text-[var(--muted)]">
              {statusQ.data?.detail ?? statusQ.data?.message ?? 'ERPNext is not connected yet. Configure ERPNext credentials in Settings to sync orders and invoices.'}
            </span>
          </div>
        </Panel>
      ) : (
        <DataTable
          rows={rows}
          loading={docsQ.isLoading}
          rowKey={(r, i) => r.name ?? i}
          emptyTitle={`No ${doctype} records`}
          columns={[
            { key: 'name', header: 'Document', render: (r) => <span className="font-mono text-xs font-medium">{r.name}</span> },
            { key: 'party', header: 'Party', render: (r) => r.customer ?? r.supplier ?? r.party ?? '—' },
            { key: 'grand_total', header: 'Total', align: 'right', render: (r) => formatMoney(r.grand_total) },
            { key: 'date', header: 'Date', render: (r) => formatDate(r.transaction_date ?? r.posting_date) },
            { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? 'draft'} /> },
          ]}
        />
      )}
    </div>
  );
}
