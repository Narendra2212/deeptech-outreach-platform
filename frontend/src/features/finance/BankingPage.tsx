import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatMoney } from '@/lib/api';

export function BankingPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'lines' | 'accounts' | 'rules'>('lines');
  const [createKind, setCreateKind] = useState<'account' | 'rule' | null>(null);

  const linesQ = useQuery({
    queryKey: ['banking-lines'],
    queryFn: () => api.get<any>('/api/banking/lines'),
    enabled: tab === 'lines',
  });
  const accountsQ = useQuery({
    queryKey: ['banking-accounts'],
    queryFn: () => api.get<any>('/api/banking/accounts'),
    enabled: tab === 'accounts',
  });
  const rulesQ = useQuery({
    queryKey: ['banking-rules'],
    queryFn: () => api.get<any>('/api/banking/rules'),
    enabled: tab === 'rules',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Banking"
        description="Bank statements, RazorpayX feeds, reconciliation lines, and auto-matching rules."
        actions={
          tab === 'accounts' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('account')}>
              Add bank account
            </Button>
          ) : tab === 'rules' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('rule')}>
              Add rule
            </Button>
          ) : null
        }
        tabs={[
          { id: 'lines', label: 'Statement lines' },
          { id: 'accounts', label: 'Accounts' },
          { id: 'rules', label: 'Matching rules' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'lines' ? (
        <DataTable
          rows={unwrap(linesQ.data, 'lines')}
          loading={linesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No bank statement lines"
          columns={[
            { key: 'posted_on', header: 'Date', sortable: true, render: (r) => formatDate(r.posted_on ?? r.date) },
            { key: 'description', header: 'Description', render: (r) => <span className="font-medium">{r.description ?? r.narration ?? '—'}</span> },
            { key: 'amount', header: 'Amount', align: 'right', render: (r) => formatMoney(r.amount, r.currency ?? '') },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
          ]}
        />
      ) : null}

      {tab === 'accounts' ? (
        <DataTable
          rows={unwrap(accountsQ.data, 'accounts')}
          loading={accountsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No bank accounts configured"
          columns={[
            { key: 'name', header: 'Account', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'bank', header: 'Bank', render: (r) => r.bank ?? '—' },
            { key: 'last_digits', header: 'Last digits', render: (r) => <span className="font-mono text-xs">{r.last_digits ?? '—'}</span> },
            { key: 'currency', header: 'Currency', render: (r) => r.currency ?? 'INR' },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active ? 'active' : 'disabled'} /> },
          ]}
        />
      ) : null}

      {tab === 'rules' ? (
        <DataTable
          rows={unwrap(rulesQ.data, 'rules')}
          loading={rulesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No matching rules defined"
          columns={[
            { key: 'contains', header: 'Contains', render: (r) => <span className="font-mono text-xs">{r.contains}</span> },
            { key: 'meaning', header: 'Meaning', render: (r) => r.meaning ?? '—' },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active ? 'active' : 'disabled'} /> },
          ]}
        />
      ) : null}

      <FormDrawer
        open={createKind === 'account'}
        onClose={() => setCreateKind(null)}
        title="Add bank account"
        submitLabel="Add account"
        fields={[
          { name: 'name', label: 'Account label', required: true },
          { name: 'bank', label: 'Bank name', required: true, span: 1 },
          { name: 'last_digits', label: 'Last 4 digits', span: 1 },
          { name: 'currency', label: 'Currency', defaultValue: 'INR', span: 1 },
          { name: 'is_fed', label: 'Connected to live feed', type: 'checkbox', span: 1 },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/banking/accounts', { ...vals, records_payments: true });
          toast.success('Bank account added');
          void qc.invalidateQueries({ queryKey: ['banking-accounts'] });
        }}
      />

      <FormDrawer
        open={createKind === 'rule'}
        onClose={() => setCreateKind(null)}
        title="Add reconciliation rule"
        submitLabel="Save rule"
        fields={[
          { name: 'contains', label: 'Narration contains', required: true },
          { name: 'meaning', label: 'Classification / meaning', required: true },
          { name: 'note', label: 'Note' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/banking/rules', vals);
          toast.success('Rule added');
          void qc.invalidateQueries({ queryKey: ['banking-rules'] });
        }}
      />
    </div>
  );
}
