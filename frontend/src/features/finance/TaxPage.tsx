import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, downloadBlob, formatDate, formatMoney } from '@/lib/api';

type TaxTab = 'papers' | 'bills' | 'portal' | 'invoices' | 'tds' | 'rates';

export function TaxPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<TaxTab>('papers');
  const [createPaperOpen, setCreatePaperOpen] = useState(false);

  const papersQ = useQuery({ queryKey: ['tax-papers'], queryFn: () => api.get<any>('/api/tax/papers'), enabled: tab === 'papers' });
  const billsQ = useQuery({ queryKey: ['tax-bills'], queryFn: () => api.get<any>('/api/tax/bills'), enabled: tab === 'bills' });
  const portalQ = useQuery({ queryKey: ['tax-portal'], queryFn: () => api.get<any>('/api/tax/portal'), enabled: tab === 'portal' });
  const invQ = useQuery({ queryKey: ['tax-invoices'], queryFn: () => api.get<any>('/api/tax/invoices'), enabled: tab === 'invoices' });
  const tdsQ = useQuery({ queryKey: ['tax-deposits'], queryFn: () => api.get<any>('/api/tax/deposits'), enabled: tab === 'tds' });
  const ratesQ = useQuery({ queryKey: ['tax-rates'], queryFn: () => api.get<any>('/api/tax/rates'), enabled: tab === 'rates' });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="GST & TDS"
        description="Indian tax working papers, GSTR-2B reconciliation, sales invoices, TDS deposits, and tax rates."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreatePaperOpen(true)}>
            Prepare working paper
          </Button>
        }
        tabs={[
          { id: 'papers', label: 'Working papers' },
          { id: 'bills', label: 'Purchase bills' },
          { id: 'portal', label: 'GSTR-2B' },
          { id: 'invoices', label: 'Sales invoices' },
          { id: 'tds', label: 'TDS deposits' },
          { id: 'rates', label: 'Rates' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as TaxTab)}
      />

      {tab === 'papers' ? (
        <DataTable
          rows={unwrap(papersQ.data, 'papers')}
          loading={papersQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No tax working papers yet"
          columns={[
            { key: 'kind', header: 'Type', render: (r) => <span className="font-mono text-xs uppercase font-medium">{r.kind}</span> },
            { key: 'period', header: 'Period', render: (r) => <span className="font-mono text-xs">{r.period}</span> },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? 'draft'} /> },
            {
              key: 'export',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Download className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    try {
                      const blob = await api.file(`/api/tax/papers/${r.id}/export`);
                      downloadBlob(blob, `${r.kind}-${r.period}.csv`);
                    } catch (err) {
                      toast.error(err instanceof Error ? err.message : 'Export failed');
                    }
                  }}
                >
                  Export
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'bills' ? (
        <DataTable
          rows={unwrap(billsQ.data, 'bills')}
          loading={billsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No purchase bills for tax review"
          columns={[
            { key: 'vendor', header: 'Vendor', render: (r) => <span className="font-medium">{r.vendor}</span> },
            { key: 'number', header: 'Bill #', render: (r) => <span className="font-mono text-xs">{r.number}</span> },
            { key: 'taxable', header: 'Taxable', align: 'right', render: (r) => formatMoney(r.taxable) },
            { key: 'tds', header: 'TDS', render: (r) => <StatusBadge status={r.tds ?? 'none'} /> },
          ]}
        />
      ) : null}

      {tab === 'portal' ? (
        <DataTable
          rows={unwrap(portalQ.data, 'entries')}
          loading={portalQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No GSTR-2B portal lines"
          columns={[
            { key: 'supplier', header: 'Supplier', render: (r) => r.supplier_name ?? r.gstin ?? '—' },
            { key: 'invoice', header: 'Invoice #', render: (r) => <span className="font-mono text-xs">{r.invoice_number ?? '—'}</span> },
            { key: 'tax', header: 'Tax', align: 'right', render: (r) => formatMoney(r.total_tax ?? r.tax) },
            { key: 'state', header: 'Match', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
          ]}
        />
      ) : null}

      {tab === 'invoices' ? (
        <DataTable
          rows={unwrap(invQ.data, 'invoices')}
          loading={invQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No sales invoices recorded"
          columns={[
            { key: 'number', header: 'Invoice #', render: (r) => <span className="font-mono text-xs font-medium">{r.number}</span> },
            { key: 'customer', header: 'Customer', render: (r) => r.customer },
            { key: 'issued_on', header: 'Issued', render: (r) => formatDate(r.issued_on) },
            { key: 'taxable', header: 'Taxable', align: 'right', render: (r) => formatMoney(r.taxable) },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
          ]}
        />
      ) : null}

      {tab === 'tds' ? (
        <DataTable
          rows={unwrap(tdsQ.data, 'deposits')}
          loading={tdsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No TDS deposits recorded"
          columns={[
            { key: 'period', header: 'Period', render: (r) => <span className="font-mono text-xs">{r.period}</span> },
            { key: 'challan', header: 'Challan', render: (r) => <span className="font-mono text-xs">{r.challan}</span> },
            { key: 'tax', header: 'Tax paid', align: 'right', render: (r) => formatMoney(r.tax) },
            { key: 'paid_on', header: 'Paid on', render: (r) => formatDate(r.paid_on) },
          ]}
        />
      ) : null}

      {tab === 'rates' ? (
        <DataTable
          rows={unwrap(ratesQ.data, 'rates')}
          loading={ratesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No tax rates configured"
          columns={[
            { key: 'kind', header: 'Kind', render: (r) => <span className="uppercase text-xs font-mono">{r.kind}</span> },
            { key: 'code', header: 'Section / Code', render: (r) => <span className="font-mono text-xs font-medium">{r.code}</span> },
            { key: 'description', header: 'Description', render: (r) => r.description },
            { key: 'percent', header: 'Rate', align: 'right', render: (r) => `${r.percent}%` },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createPaperOpen}
        onClose={() => setCreatePaperOpen(false)}
        title="Prepare tax working paper"
        submitLabel="Prepare"
        fields={[
          { name: 'kind', label: 'Tax kind', type: 'select', defaultValue: 'gst', options: ['gst', 'tds'], span: 1 },
          { name: 'period', label: 'Period (YYYY-MM)', required: true, placeholder: '2026-12', span: 1 },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/tax/papers', vals);
          toast.success('Working paper prepared');
          void qc.invalidateQueries({ queryKey: ['tax-papers'] });
        }}
      />
    </div>
  );
}
