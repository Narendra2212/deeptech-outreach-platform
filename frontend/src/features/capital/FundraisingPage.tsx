import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Download, Plus, Send, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, downloadBlob, formatDate, formatMoney } from '@/lib/api';

type Tab = 'rounds' | 'investors' | 'messages' | 'data_room';

export function FundraisingPage({ initialTab = 'rounds' }: { initialTab?: Tab }) {
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>(initialTab);
  const [createKind, setCreateKind] = useState<'round' | 'investor' | null>(null);
  const [selectedRoundId, setSelectedRoundId] = useState<number | null>(null);

  const roundsQ = useQuery({
    queryKey: ['fundraising-rounds'],
    queryFn: () => api.get<any>('/api/fundraising/rounds'),
  });
  const roundDetailQ = useQuery({
    queryKey: ['fundraising-round', selectedRoundId],
    queryFn: () => api.get<any>(`/api/fundraising/rounds/${selectedRoundId}`),
    enabled: selectedRoundId !== null,
  });
  const roundTargetsQ = useQuery({
    queryKey: ['fundraising-round-targets', selectedRoundId],
    queryFn: () => api.get<any>(`/api/fundraising/rounds/${selectedRoundId}/targets`),
    enabled: selectedRoundId !== null,
  });
  const investorsQ = useQuery({
    queryKey: ['fundraising-investors'],
    queryFn: () => api.get<any>('/api/fundraising/investors', { limit: 500 }),
    enabled: tab === 'investors',
  });
  const messagesQ = useQuery({
    queryKey: ['fundraising-messages'],
    queryFn: () => api.get<any>('/api/fundraising/messages', { limit: 200 }),
    enabled: tab === 'messages',
  });
  const filesQ = useQuery({
    queryKey: ['fundraising-files'],
    queryFn: () => api.get<any>('/api/fundraising/files'),
    enabled: tab === 'data_room',
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));
  const rounds = unwrap(roundsQ.data, 'rounds');
  const investors = unwrap(investorsQ.data, 'investors');
  const messages = unwrap(messagesQ.data, 'messages');
  const files = unwrap(filesQ.data, 'files');
  const roundTargets = unwrap(roundTargetsQ.data, 'targets');

  const approveMsg = useMutation({
    mutationFn: (id: number) => api.post(`/api/fundraising/messages/${id}/approve`, {}),
    onSuccess: () => {
      toast.success('Investor message approved');
      void qc.invalidateQueries({ queryKey: ['fundraising-messages'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const sendMsg = useMutation({
    mutationFn: (id: number) => api.post(`/api/fundraising/messages/${id}/reserve-send`, {}),
    onSuccess: () => {
      toast.success('Queued to send');
      void qc.invalidateQueries({ queryKey: ['fundraising-messages'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  return (
    <div>
      <PageHeader
        title="Fundraising & Investors"
        description="Manage capital rounds, investor pipeline, AI pitch & discovery, outreach, and data room."
        actions={
          tab === 'investors' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('investor')}>
              New investor
            </Button>
          ) : tab === 'rounds' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateKind('round')}>
              New round
            </Button>
          ) : null
        }
        tabs={[
          { id: 'rounds', label: 'Rounds', count: rounds.length },
          { id: 'investors', label: 'Investors' },
          { id: 'messages', label: 'Investor outreach' },
          { id: 'data_room', label: 'Data room' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as Tab)}
      />

      {tab === 'rounds' ? (
        <DataTable
          rows={rounds}
          loading={roundsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedRoundId(r.id)}
          emptyTitle="No fundraising rounds yet"
          columns={[
            { key: 'name', header: 'Round', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'stage', header: 'Stage', render: (r) => <StatusBadge status={r.stage ?? 'seed'} /> },
            { key: 'target_amount', header: 'Target', align: 'right', render: (r) => formatMoney(r.target_amount) },
            { key: 'instrument', header: 'Instrument', render: (r) => r.instrument ?? '—' },
            { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? 'active'} /> },
          ]}
        />
      ) : null}

      {tab === 'investors' ? (
        <DataTable
          rows={investors}
          loading={investorsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No investors tracked"
          columns={[
            { key: 'name', header: 'Firm / Investor', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'investor_type', header: 'Type', render: (r) => <StatusBadge status={r.investor_type ?? 'vc'} tone="neutral" /> },
            { key: 'headquarters', header: 'HQ', render: (r) => r.headquarters ?? '—' },
            { key: 'website', header: 'Website', render: (r) => <span className="font-mono text-xs text-[var(--muted)]">{r.website ?? '—'}</span> },
            {
              key: 'research',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Sparkles className="h-3 w-3" />}
                  onClick={async () => {
                    await api.post(`/api/fundraising/investors/${r.id}/research`, {});
                    toast.success(`Research queued for ${r.name}`);
                  }}
                >
                  Research
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'messages' ? (
        <DataTable
          rows={messages}
          loading={messagesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No investor outreach messages"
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

      {tab === 'data_room' ? (
        <DataTable
          rows={files}
          loading={filesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="Data room is empty"
          columns={[
            { key: 'title', header: 'Document', sortable: true, render: (r) => <span className="font-medium">{r.title ?? r.filename}</span> },
            { key: 'category', header: 'Category', render: (r) => r.category ?? '—' },
            { key: 'access', header: 'Access', render: (r) => <StatusBadge status={r.access ?? 'internal'} /> },
            { key: 'created_at', header: 'Added', render: (r) => formatDate(r.created_at) },
            {
              key: 'dl',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Download className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    const blob = await api.file(`/api/fundraising/files/${r.id}/content`);
                    downloadBlob(blob, r.filename ?? `${r.title}.pdf`);
                  }}
                >
                  Download
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      <SlideOver
        open={selectedRoundId !== null}
        onClose={() => setSelectedRoundId(null)}
        title={roundDetailQ.data?.name ?? 'Round'}
        description={roundDetailQ.data ? `Target: ${formatMoney(roundDetailQ.data.target_amount)} · Stage: ${roundDetailQ.data.stage ?? ''}` : undefined}
        width="xl"
      >
        {roundDetailQ.data ? (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="primary"
                icon={<Sparkles className="h-3.5 w-3.5" />}
                onClick={async () => {
                  await api.post(`/api/fundraising/rounds/${roundDetailQ.data.id}/rank`, {});
                  toast.success('Targets ranked');
                  void qc.invalidateQueries({ queryKey: ['fundraising-round-targets', selectedRoundId] });
                }}
              >
                Rank targets
              </Button>
              <Button
                size="sm"
                variant="secondary"
                icon={<Download className="h-3.5 w-3.5" />}
                onClick={async () => {
                  const blob = await api.file(`/api/fundraising/rounds/${roundDetailQ.data.id}/pitch.pdf`);
                  downloadBlob(blob, `${roundDetailQ.data.name}-pitch.pdf`);
                }}
              >
                Pitch PDF
              </Button>
            </div>
            <Panel title={`Target investors (${roundTargets.length})`}>
              {roundTargets.length === 0 ? (
                <p className="text-xs text-[var(--muted)]">No targets in this round yet.</p>
              ) : (
                <ul className="divide-y divide-[var(--border)] text-sm">
                  {roundTargets.map((t: any) => (
                    <li key={t.id} className="flex items-center justify-between py-2">
                      <div>
                        <div className="font-medium">{t.firm_name ?? t.investor_name ?? `Target #${t.id}`}</div>
                        <div className="text-xs text-[var(--muted)]">{t.owner_note ?? t.priority ?? ''}</div>
                      </div>
                      <StatusBadge status={t.stage ?? 'identified'} />
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>
        ) : null}
      </SlideOver>

      <FormDrawer
        open={createKind === 'round'}
        onClose={() => setCreateKind(null)}
        title="New fundraising round"
        submitLabel="Create round"
        fields={[
          { name: 'name', label: 'Round name', required: true, placeholder: 'Seed Round 2026' },
          { name: 'stage', label: 'Stage', type: 'select', defaultValue: 'seed', options: ['pre_seed', 'seed', 'series_a', 'bridge'], span: 1 },
          { name: 'target_amount', label: 'Target amount', span: 1 },
          {
            name: 'instrument',
            label: 'Instrument',
            type: 'select',
            defaultValue: 'safe',
            options: ['safe', 'equity', 'ccps', 'ccd', 'convertible_note', 'debt', 'undecided'],
            span: 1,
          },
          { name: 'country', label: 'Country', defaultValue: 'India', span: 1 },
          { name: 'thesis', label: 'Investment thesis', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/fundraising/rounds', {
            ...vals,
            sectors: ['deeptech'],
            use_of_funds: [],
          });
          toast.success('Round created');
          void qc.invalidateQueries({ queryKey: ['fundraising-rounds'] });
        }}
      />

      <FormDrawer
        open={createKind === 'investor'}
        onClose={() => setCreateKind(null)}
        title="New investor firm"
        submitLabel="Add investor"
        fields={[
          { name: 'name', label: 'Firm or angel name', required: true },
          { name: 'investor_type', label: 'Type', type: 'select', defaultValue: 'vc', options: ['vc', 'angel', 'family_office', 'cvc', 'government'], span: 1 },
          { name: 'headquarters', label: 'Headquarters', span: 1 },
          { name: 'website', label: 'Website' },
          { name: 'description', label: 'Description', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/fundraising/investors', vals);
          toast.success('Investor added');
          void qc.invalidateQueries({ queryKey: ['fundraising-investors'] });
        }}
      />
    </div>
  );
}
