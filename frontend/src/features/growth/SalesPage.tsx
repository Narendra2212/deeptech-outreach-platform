import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Search as SearchIcon, Send, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { ErrorBanner, PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatMoney } from '@/lib/api';

type SalesTab =
  | 'leads'
  | 'accounts'
  | 'opportunities'
  | 'orders'
  | 'messages'
  | 'tenders'
  | 'products'
  | 'capabilities'
  | 'segments';

const SALES_TABS: { id: SalesTab; label: string }[] = [
  { id: 'leads', label: 'Leads' },
  { id: 'accounts', label: 'Accounts' },
  { id: 'opportunities', label: 'Opportunities' },
  { id: 'orders', label: 'Orders' },
  { id: 'messages', label: 'Messages' },
  { id: 'tenders', label: 'Tenders' },
  { id: 'products', label: 'Products' },
  { id: 'capabilities', label: 'Capabilities' },
  { id: 'segments', label: 'Segments' },
];

export function SalesPage({ initialTab = 'leads' }: { initialTab?: SalesTab }) {
  const qc = useQueryClient();
  const [tab, setTab] = useState<SalesTab>(initialTab);
  const [createKind, setCreateKind] = useState<'account' | 'lead' | 'product' | 'tender' | 'segment' | null>(null);
  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null);

  const leadsQ = useQuery({
    queryKey: ['sales-leads'],
    queryFn: () => api.get<any>('/api/sales/leads', { limit: 500 }),
    enabled: tab === 'leads',
  });
  const accountsQ = useQuery({
    queryKey: ['sales-accounts'],
    queryFn: () => api.get<any>('/api/sales/accounts', { limit: 500 }),
    enabled: tab === 'accounts' || createKind === 'lead',
  });
  const oppsQ = useQuery({
    queryKey: ['sales-opps'],
    queryFn: () => api.get<any>('/api/sales/opportunities', { limit: 500 }),
    enabled: tab === 'opportunities',
  });
  const ordersQ = useQuery({
    queryKey: ['sales-orders'],
    queryFn: () => api.get<any>('/api/sales/orders', { limit: 500 }),
    enabled: tab === 'orders',
  });
  const msgsQ = useQuery({
    queryKey: ['sales-messages'],
    queryFn: () => api.get<any>('/api/sales/messages', { limit: 200 }),
    enabled: tab === 'messages',
  });
  const tendersQ = useQuery({
    queryKey: ['sales-tenders'],
    queryFn: () => api.get<any>('/api/sales/tenders', { limit: 200 }),
    enabled: tab === 'tenders',
  });
  const productsQ = useQuery({
    queryKey: ['sales-products'],
    queryFn: () => api.get<any>('/api/sales/products'),
    enabled: tab === 'products',
  });
  const capsQ = useQuery({
    queryKey: ['sales-caps'],
    queryFn: () => api.get<any>('/api/sales/capabilities'),
    enabled: tab === 'capabilities',
  });
  const segmentsQ = useQuery({
    queryKey: ['sales-segments'],
    queryFn: () => api.get<any>('/api/sales/segments'),
    enabled: tab === 'segments',
  });
  const accountDetailQ = useQuery({
    queryKey: ['sales-account-detail', selectedAccountId],
    queryFn: () => api.get<any>(`/api/sales/accounts/${selectedAccountId}`),
    enabled: selectedAccountId !== null,
  });

  const unwrap = (d: any, key: string) => (Array.isArray(d) ? d : (d?.[key] ?? d?.items ?? []));
  const accounts = unwrap(accountsQ.data, 'accounts');
  const leads = unwrap(leadsQ.data, 'leads');
  const opps = unwrap(oppsQ.data, 'opportunities');
  const orders = unwrap(ordersQ.data, 'orders');
  const messages = unwrap(msgsQ.data, 'messages');
  const tenders = unwrap(tendersQ.data, 'tenders');
  const products = unwrap(productsQ.data, 'products');
  const capabilities = unwrap(capsQ.data, 'capabilities');
  const segments = unwrap(segmentsQ.data, 'segments');

  const approveMsg = useMutation({
    mutationFn: (id: number) => api.post(`/api/sales/messages/${id}/approve`, {}),
    onSuccess: () => {
      toast.success('Message approved');
      void qc.invalidateQueries({ queryKey: ['sales-messages'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const sendMsg = useMutation({
    mutationFn: (id: number) => api.post(`/api/sales/messages/${id}/reserve-send`, {}),
    onSuccess: () => {
      toast.success('Queued to send');
      void qc.invalidateQueries({ queryKey: ['sales-messages'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const researchAccount = useMutation({
    mutationFn: (id: number) => api.post(`/api/sales/accounts/${id}/research`, {}),
    onSuccess: () => {
      toast.success('Account research started');
      void qc.invalidateQueries({ queryKey: ['sales-account-detail', selectedAccountId] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const discoverSegment = useMutation({
    mutationFn: (id: number) => api.post(`/api/sales/segments/${id}/discover`, {}),
    onSuccess: () => toast.success('Segment discovery queued'),
    onError: (e: Error) => toast.error(e.message),
  });

  const activeError =
    (tab === 'leads' && leadsQ.error) ||
    (tab === 'accounts' && accountsQ.error) ||
    (tab === 'opportunities' && oppsQ.error) ||
    (tab === 'orders' && ordersQ.error) ||
    (tab === 'messages' && msgsQ.error) ||
    null;

  return (
    <div>
      <PageHeader
        title="Sales CRM"
        description="B2B accounts, leads, opportunities, tenders, client outreach, and product catalog."
        actions={
          <div className="flex flex-wrap gap-2">
            {tab === 'accounts' ? (
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('account')}>
                New account
              </Button>
            ) : null}
            {tab === 'leads' ? (
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('lead')}>
                New lead
              </Button>
            ) : null}
            {tab === 'products' ? (
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('product')}>
                New product
              </Button>
            ) : null}
            {tab === 'tenders' ? (
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('tender')}>
                New tender
              </Button>
            ) : null}
            {tab === 'segments' ? (
              <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('segment')}>
                New segment
              </Button>
            ) : null}
          </div>
        }
        tabs={SALES_TABS}
        activeTab={tab}
        onTabChange={(id) => setTab(id as SalesTab)}
      />

      {activeError ? <ErrorBanner message={activeError.message} /> : null}

      {tab === 'leads' ? (
        <DataTable
          rows={leads}
          loading={leadsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No B2B leads yet"
          columns={[
            { key: 'title', header: 'Lead', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'account_name', header: 'Account', sortable: true, render: (r) => r.account_name ?? r.account?.name ?? '—' },
            { key: 'stage', header: 'Stage', sortable: true, render: (r) => <StatusBadge status={r.stage ?? 'new'} /> },
            { key: 'estimated_value', header: 'Est. value', align: 'right', render: (r) => formatMoney(r.estimated_value) },
            { key: 'next_follow_up_on', header: 'Follow-up', render: (r) => formatDate(r.next_follow_up_on) },
            {
              key: 'convert',
              header: '',
              align: 'right',
              render: (r) =>
                r.stage !== 'converted' ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={async () => {
                      await api.post(`/api/sales/leads/${r.id}/convert`, {});
                      toast.success('Converted to opportunity');
                      void qc.invalidateQueries({ queryKey: ['sales-leads'] });
                    }}
                  >
                    Convert
                  </Button>
                ) : null,
            },
          ]}
        />
      ) : null}

      {tab === 'accounts' ? (
        <DataTable
          rows={accounts}
          loading={accountsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedAccountId(r.id)}
          emptyTitle="No accounts yet"
          columns={[
            { key: 'name', header: 'Account', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'domain', header: 'Domain', render: (r) => <span className="font-mono text-xs text-[var(--muted)]">{r.domain ?? '—'}</span> },
            { key: 'kind', header: 'Kind', render: (r) => <StatusBadge status={r.kind ?? 'prospect'} /> },
            { key: 'industry', header: 'Industry', render: (r) => r.industry ?? '—' },
            { key: 'country', header: 'Location', render: (r) => [r.city, r.country].filter(Boolean).join(', ') || '—' },
          ]}
        />
      ) : null}

      {tab === 'opportunities' ? (
        <DataTable
          rows={opps}
          loading={oppsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No opportunities yet"
          columns={[
            { key: 'name', header: 'Opportunity', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'account_name', header: 'Account', render: (r) => r.account_name ?? '—' },
            { key: 'stage', header: 'Stage', sortable: true, render: (r) => <StatusBadge status={r.stage ?? 'qualified'} /> },
            { key: 'expected_value', header: 'Value', align: 'right', render: (r) => formatMoney(r.expected_value) },
            { key: 'probability', header: 'Prob.', align: 'right', render: (r) => (r.probability !== undefined ? `${r.probability}%` : '—') },
            { key: 'expected_close_on', header: 'Close date', render: (r) => formatDate(r.expected_close_on) },
          ]}
        />
      ) : null}

      {tab === 'orders' ? (
        <DataTable
          rows={orders}
          loading={ordersQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No orders yet"
          columns={[
            { key: 'po_number', header: 'PO #', render: (r) => <span className="font-mono text-xs font-medium">{r.po_number ?? r.id}</span> },
            { key: 'account_name', header: 'Customer', render: (r) => r.account_name ?? '—' },
            { key: 'amount', header: 'Amount', align: 'right', render: (r) => formatMoney(r.amount) },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
            { key: 'deliver_by', header: 'Deliver by', render: (r) => formatDate(r.deliver_by) },
            {
              key: 'erp',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={async () => {
                    await api.post(`/api/erp/orders/${r.id}/handoff`, {});
                    toast.success('Handed off to ERPNext');
                  }}
                >
                  ERP handoff
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'messages' ? (
        <DataTable
          rows={messages}
          loading={msgsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No client outreach messages"
          columns={[
            { key: 'recipient', header: 'Recipient', render: (r) => <span className="font-medium">{r.recipient_name ?? r.to_email ?? '—'}</span> },
            { key: 'subject', header: 'Subject', render: (r) => r.subject ?? '—' },
            { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? r.state ?? 'draft'} /> },
            {
              key: 'actions',
              header: '',
              align: 'right',
              render: (r) => (
                <div className="inline-flex gap-1.5">
                  {r.status === 'draft' || r.status === 'under_review' ? (
                    <Button size="sm" variant="secondary" onClick={() => approveMsg.mutate(r.id)}>
                      Approve
                    </Button>
                  ) : null}
                  {r.status === 'approved' ? (
                    <Button size="sm" variant="primary" icon={<Send className="h-3 w-3" />} onClick={() => sendMsg.mutate(r.id)}>
                      Send
                    </Button>
                  ) : null}
                </div>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'tenders' ? (
        <DataTable
          rows={tenders}
          loading={tendersQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No tenders tracked"
          columns={[
            { key: 'reference', header: 'Ref', render: (r) => <span className="font-mono text-xs">{r.reference}</span> },
            { key: 'title', header: 'Title', render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'buyer', header: 'Buyer', render: (r) => r.buyer ?? '—' },
            { key: 'estimated_value', header: 'Est. value', align: 'right', render: (r) => formatMoney(r.estimated_value) },
            { key: 'closes_on', header: 'Closes', render: (r) => formatDate(r.closes_on) },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'open'} /> },
          ]}
        />
      ) : null}

      {tab === 'products' ? (
        <DataTable
          rows={products}
          loading={productsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No products yet"
          columns={[
            { key: 'sku', header: 'SKU', render: (r) => <span className="font-mono text-xs">{r.sku}</span> },
            { key: 'name', header: 'Name', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'list_price', header: 'List price', align: 'right', render: (r) => formatMoney(r.list_price) },
            { key: 'floor_price', header: 'Floor price', align: 'right', render: (r) => formatMoney(r.floor_price) },
            { key: 'hsn_sac', header: 'HSN/SAC', render: (r) => r.hsn_sac ?? '—' },
          ]}
        />
      ) : null}

      {tab === 'capabilities' ? (
        <DataTable
          rows={capabilities}
          loading={capsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No capabilities recorded"
          columns={[
            { key: 'name', header: 'Capability', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'kind', header: 'Kind', render: (r) => r.kind ?? '—' },
            { key: 'valid_until', header: 'Valid until', render: (r) => formatDate(r.valid_until) },
            { key: 'verified', header: 'Status', render: (r) => <StatusBadge status={r.verified ? 'verified' : 'unverified'} /> },
          ]}
        />
      ) : null}

      {tab === 'segments' ? (
        <DataTable
          rows={segments}
          loading={segmentsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No target segments defined"
          columns={[
            { key: 'name', header: 'Segment', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'application', header: 'Application', render: (r) => r.application ?? '—' },
            { key: 'geographies', header: 'Geographies', render: (r) => (r.geographies ?? []).join(', ') || '—' },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active ? 'active' : 'paused'} /> },
            {
              key: 'discover',
              header: '',
              align: 'right',
              render: (r) => (
                <Button size="sm" variant="secondary" icon={<SearchIcon className="h-3 w-3" />} onClick={() => discoverSegment.mutate(r.id)}>
                  Discover
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      <SlideOver
        open={selectedAccountId !== null}
        onClose={() => setSelectedAccountId(null)}
        title={accountDetailQ.data?.name ?? 'Account'}
        description={accountDetailQ.data?.domain ?? undefined}
      >
        {accountDetailQ.data ? (
          <div className="space-y-4">
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="primary"
                loading={researchAccount.isPending}
                icon={<Sparkles className="h-3.5 w-3.5" />}
                onClick={() => researchAccount.mutate(accountDetailQ.data.id)}
              >
                Research account
              </Button>
            </div>
            <Panel title="Contacts">
              {(accountDetailQ.data.contacts ?? []).length === 0 ? (
                <p className="text-xs text-[var(--muted)]">No contacts yet.</p>
              ) : (
                <ul className="divide-y divide-[var(--border)] text-sm">
                  {(accountDetailQ.data.contacts ?? []).map((c: any) => (
                    <li key={c.id} className="py-2 flex justify-between">
                      <div>
                        <div className="font-medium">{c.full_name}</div>
                        <div className="text-xs text-[var(--muted)]">{c.title ?? c.buying_role ?? '—'}</div>
                      </div>
                      <div className="font-mono text-xs text-[var(--muted)]">{c.email ?? '—'}</div>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>
        ) : null}
      </SlideOver>

      <FormDrawer
        open={createKind === 'account'}
        onClose={() => setCreateKind(null)}
        title="New B2B account"
        submitLabel="Create account"
        fields={[
          { name: 'name', label: 'Company name', required: true },
          { name: 'domain', label: 'Website domain', placeholder: 'example.com', span: 1 },
          { name: 'kind', label: 'Kind', type: 'select', defaultValue: 'prospect', options: ['prospect', 'customer', 'partner', 'public_buyer'], span: 1 },
          { name: 'industry', label: 'Industry', span: 1 },
          { name: 'country', label: 'Country', defaultValue: 'India', span: 1 },
          { name: 'city', label: 'City', span: 1 },
          { name: 'gstin', label: 'GSTIN', span: 1 },
          { name: 'notes', label: 'Notes', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/sales/accounts', vals);
          toast.success('Account created');
          void qc.invalidateQueries({ queryKey: ['sales-accounts'] });
        }}
      />

      <FormDrawer
        open={createKind === 'lead'}
        onClose={() => setCreateKind(null)}
        title="New B2B lead"
        submitLabel="Create lead"
        fields={[
          { name: 'account_id', label: 'Account', type: 'select', required: true, options: accounts.map((a: any) => ({ value: String(a.id), label: a.name })) },
          { name: 'title', label: 'Lead title', required: true },
          { name: 'use_case', label: 'Use case', type: 'textarea' },
          { name: 'estimated_value', label: 'Estimated value', span: 1 },
          { name: 'next_follow_up_on', label: 'Next follow-up', type: 'date', span: 1 },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/sales/leads', { ...vals, account_id: Number(vals.account_id) });
          toast.success('Lead created');
          void qc.invalidateQueries({ queryKey: ['sales-leads'] });
        }}
      />

      <FormDrawer
        open={createKind === 'product'}
        onClose={() => setCreateKind(null)}
        title="New product"
        submitLabel="Create product"
        fields={[
          { name: 'sku', label: 'SKU', required: true, span: 1 },
          { name: 'name', label: 'Product name', required: true, span: 1 },
          { name: 'list_price', label: 'List price', span: 1 },
          { name: 'floor_price', label: 'Floor price', span: 1 },
          { name: 'hsn_sac', label: 'HSN / SAC', span: 1 },
          { name: 'tax_rate', label: 'Tax rate (%)', span: 1 },
          { name: 'description', label: 'Description', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/sales/products', vals);
          toast.success('Product created');
          void qc.invalidateQueries({ queryKey: ['sales-products'] });
        }}
      />

      <FormDrawer
        open={createKind === 'tender'}
        onClose={() => setCreateKind(null)}
        title="New tender"
        submitLabel="Create tender"
        fields={[
          { name: 'reference', label: 'Reference #', required: true, span: 1 },
          { name: 'buyer', label: 'Buyer / Authority', required: true, span: 1 },
          { name: 'title', label: 'Tender title', required: true },
          { name: 'closes_on', label: 'Closes on', type: 'date', span: 1 },
          { name: 'estimated_value', label: 'Estimated value', span: 1 },
          { name: 'scope', label: 'Scope', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/sales/tenders', vals);
          toast.success('Tender added');
          void qc.invalidateQueries({ queryKey: ['sales-tenders'] });
        }}
      />

      <FormDrawer
        open={createKind === 'segment'}
        onClose={() => setCreateKind(null)}
        title="New discovery segment"
        submitLabel="Create segment"
        fields={[
          { name: 'name', label: 'Segment name', required: true },
          { name: 'application', label: 'Application / Use case', required: true },
          { name: 'search_terms', label: 'Search terms (comma-separated)', required: true },
          { name: 'geographies', label: 'Geographies (comma-separated)', defaultValue: 'India' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/sales/segments', {
            name: vals.name,
            application: vals.application,
            search_terms: String(vals.search_terms).split(',').map((s) => s.trim()).filter(Boolean),
            geographies: String(vals.geographies).split(',').map((s) => s.trim()).filter(Boolean),
          });
          toast.success('Segment created');
          void qc.invalidateQueries({ queryKey: ['sales-segments'] });
        }}
      />
    </div>
  );
}
