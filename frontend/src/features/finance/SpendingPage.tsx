import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, StatStrip } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatMoney } from '@/lib/api';

export function SpendingPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'budgets' | 'purchases' | 'bills' | 'cash'>('budgets');
  const [createKind, setCreateKind] = useState<'budget' | 'bill' | null>(null);

  const budgetsQ = useQuery({
    queryKey: ['spending-budgets'],
    queryFn: () => api.get<any>('/api/spending/budgets'),
    enabled: tab === 'budgets',
  });
  const purchasesQ = useQuery({
    queryKey: ['spending-purchases'],
    queryFn: () => api.get<any>('/api/spending/purchases'),
    enabled: tab === 'purchases',
  });
  const billsQ = useQuery({
    queryKey: ['spending-bills'],
    queryFn: () => api.get<any>('/api/spending/bills'),
    enabled: tab === 'bills',
  });
  const outlookQ = useQuery({
    queryKey: ['spending-outlook'],
    queryFn: () => api.get<any>('/api/spending/outlook'),
    enabled: tab === 'cash',
  });
  const costsQ = useQuery({
    queryKey: ['spending-monthly-costs'],
    queryFn: () => api.get<any>('/api/spending/monthly-costs'),
    enabled: tab === 'cash',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Spending & Budgets"
        description="Department budgets, purchase approvals, vendor bills, and cash outlook."
        actions={
          tab === 'budgets' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('budget')}>
              New budget
            </Button>
          ) : tab === 'bills' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('bill')}>
              Record bill
            </Button>
          ) : null
        }
        tabs={[
          { id: 'budgets', label: 'Budgets' },
          { id: 'purchases', label: 'Purchases' },
          { id: 'bills', label: 'Vendor bills' },
          { id: 'cash', label: 'Cash outlook' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'budgets' ? (
        <DataTable
          rows={unwrap(budgetsQ.data, 'budgets')}
          loading={budgetsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No budgets configured"
          columns={[
            { key: 'name', header: 'Budget', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'period', header: 'Window', render: (r) => `${formatDate(r.starts_on)} → ${formatDate(r.ends_on)}` },
            { key: 'total', header: 'Allocated', align: 'right', render: (r) => formatMoney(r.totals?.agreed ?? r.total_allocated ?? r.total, r.currency ?? '') },
            { key: 'spent', header: 'Spent', align: 'right', render: (r) => formatMoney(r.totals?.paid ?? r.totals?.billed ?? r.total_spent ?? r.spent, r.currency ?? '') },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'active'} /> },
          ]}
        />
      ) : null}

      {tab === 'purchases' ? (
        <DataTable
          rows={unwrap(purchasesQ.data, 'purchases')}
          loading={purchasesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No purchase requests"
          columns={[
            { key: 'title', header: 'Request', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'vendor', header: 'Vendor', render: (r) => r.vendor ?? '—' },
            { key: 'total', header: 'Total', align: 'right', render: (r) => formatMoney(r.total, r.currency ?? '') },
            { key: 'needed_by', header: 'Needed by', render: (r) => formatDate(r.needed_by) },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? 'draft'} /> },
          ]}
        />
      ) : null}

      {tab === 'bills' ? (
        <DataTable
          rows={unwrap(billsQ.data, 'bills')}
          loading={billsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No vendor bills"
          columns={[
            { key: 'number', header: 'Bill #', render: (r) => <span className="font-mono text-xs">{r.number}</span> },
            { key: 'vendor', header: 'Vendor', sortable: true, render: (r) => <span className="font-medium">{r.vendor}</span> },
            { key: 'amount', header: 'Amount', align: 'right', render: (r) => formatMoney(r.amount, r.currency ?? '') },
            { key: 'due_on', header: 'Due', render: (r) => formatDate(r.due_on) },
            { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? 'draft'} /> },
          ]}
        />
      ) : null}

      {tab === 'cash' ? (
        <div className="space-y-4">
          {(() => {
            const firstCur = Array.isArray(outlookQ.data?.currencies) ? outlookQ.data.currencies[0] : null;
            const curCode = firstCur?.currency ?? '';
            const bal = firstCur?.balance?.amount ?? outlookQ.data?.balance ?? outlookQ.data?.cash;
            const fixed = firstCur?.monthly_fixed ?? firstCur?.fixed_monthly ?? outlookQ.data?.monthly_fixed;
            const unpaid = firstCur?.unpaid_bills ?? firstCur?.bills_due ?? outlookQ.data?.unpaid_bills;
            const runway = firstCur?.runway_months ?? outlookQ.data?.runway_months ?? '—';
            return (
              <StatStrip
                items={[
                  { label: 'Current balance', value: formatMoney(bal, curCode) },
                  { label: 'Monthly fixed', value: formatMoney(fixed, curCode) },
                  { label: 'Unpaid bills', value: formatMoney(unpaid, curCode) },
                  { label: 'Runway (months)', value: runway },
                ]}
              />
            );
          })()}
          <DataTable
            rows={unwrap(costsQ.data, 'costs')}
            loading={costsQ.isLoading}
            rowKey={(r, i) => r.id ?? i}
            emptyTitle="No recurring monthly costs"
            columns={[
              { key: 'name', header: 'Monthly cost', render: (r) => <span className="font-medium">{r.name}</span> },
              { key: 'amount', header: 'Amount', align: 'right', render: (r) => formatMoney(r.amount, r.currency ?? '') },
              { key: 'starts_on', header: 'Starts', render: (r) => formatDate(r.starts_on) },
              { key: 'ends_on', header: 'Ends', render: (r) => formatDate(r.ends_on) },
            ]}
          />
        </div>
      ) : null}

      <FormDrawer
        open={createKind === 'budget'}
        onClose={() => setCreateKind(null)}
        title="New budget"
        submitLabel="Create budget"
        fields={[
          { name: 'name', label: 'Budget name', required: true },
          { name: 'starts_on', label: 'Starts on', type: 'date', span: 1 },
          { name: 'ends_on', label: 'Ends on', type: 'date', span: 1 },
          { name: 'category', label: 'Primary line category', defaultValue: 'Engineering', span: 1 },
          { name: 'amount', label: 'Line amount', required: true, span: 1 },
          { name: 'reason', label: 'Reason', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/spending/budgets', {
            name: vals.name,
            starts_on: vals.starts_on || undefined,
            ends_on: vals.ends_on || undefined,
            reason: vals.reason || undefined,
            lines: [{ category: vals.category || 'General', amount: String(vals.amount) }],
          });
          toast.success('Budget created');
          void qc.invalidateQueries({ queryKey: ['spending-budgets'] });
        }}
      />

      <FormDrawer
        open={createKind === 'bill'}
        onClose={() => setCreateKind(null)}
        title="Record vendor bill"
        submitLabel="Save bill"
        fields={[
          { name: 'vendor', label: 'Vendor', required: true, span: 1 },
          { name: 'number', label: 'Invoice / Bill #', required: true, span: 1 },
          { name: 'billed_on', label: 'Billed on', type: 'date', required: true, span: 1 },
          { name: 'due_on', label: 'Due on', type: 'date', span: 1 },
          { name: 'amount', label: 'Amount', required: true, span: 1 },
          { name: 'currency', label: 'Currency', defaultValue: 'INR', span: 1 },
          { name: 'note', label: 'Note', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/spending/bills', vals);
          toast.success('Bill recorded');
          void qc.invalidateQueries({ queryKey: ['spending-bills'] });
        }}
      />
    </div>
  );
}
