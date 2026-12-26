import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Pause, Play, Plus, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';

export function CampaignsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'all' | 'sending_mode' | 'do_not_contact'>('all');
  const [aiOpen, setAiOpen] = useState(false);
  const [suppressOpen, setSuppressOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  const listQ = useQuery({
    queryKey: ['campaigns'],
    queryFn: () => api.get<any>('/api/campaigns'),
  });
  const detailQ = useQuery({
    queryKey: ['campaign', selectedId],
    queryFn: () => api.get<any>(`/api/campaigns/${selectedId}`),
    enabled: selectedId !== null,
  });
  const modesQ = useQuery({
    queryKey: ['sending-modes'],
    queryFn: () => api.get<any>('/api/sending-modes'),
    enabled: tab === 'sending_mode',
  });
  const suppQ = useQuery({
    queryKey: ['suppressions'],
    queryFn: () => api.get<any>('/api/suppressions', { limit: 500 }),
    enabled: tab === 'do_not_contact',
  });

  const action = useMutation({
    mutationFn: ({ id, op, body }: { id: number; op: string; body?: unknown }) =>
      api.post(`/api/campaigns/${id}/${op}`, body ?? {}),
    onSuccess: (_, v) => {
      toast.success(`Campaign ${v.op}`);
      void qc.invalidateQueries({ queryKey: ['campaigns'] });
      void qc.invalidateQueries({ queryKey: ['campaign', v.id] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const campaigns = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.campaigns ?? listQ.data?.items ?? []);
  const modes = Array.isArray(modesQ.data) ? modesQ.data : (modesQ.data?.modes ?? modesQ.data?.areas ?? []);
  const suppressions = Array.isArray(suppQ.data) ? suppQ.data : (suppQ.data?.suppressions ?? suppQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Email campaigns"
        description="AI-assisted outbound sequences, sending rate limits, and suppression lists."
        actions={
          tab === 'do_not_contact' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setSuppressOpen(true)}>
              Add suppression
            </Button>
          ) : (
            <Button variant="primary" size="sm" icon={<Sparkles className="h-3.5 w-3.5" />} onClick={() => setAiOpen(true)}>
              New AI campaign
            </Button>
          )
        }
        tabs={[
          { id: 'all', label: 'Campaigns', count: campaigns.length },
          { id: 'sending_mode', label: 'Sending modes' },
          { id: 'do_not_contact', label: 'Do not contact' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'all' ? (
        <DataTable
          rows={campaigns}
          loading={listQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedId(r.id)}
          emptyTitle="No email campaigns yet"
          emptyDescription="Launch an AI-assisted campaign to find companies, draft emails, and review before sending."
          columns={[
            { key: 'name', header: 'Campaign', sortable: true, render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'audience', header: 'Audience', render: (r) => <StatusBadge status={r.audience ?? 'sales'} /> },
            { key: 'state', header: 'Status', sortable: true, render: (r) => <StatusBadge status={r.state ?? r.status ?? 'draft'} /> },
            { key: 'people_count', header: 'People', align: 'right', render: (r) => r.people_count ?? r.recipients_count ?? 0 },
            { key: 'daily_limit', header: 'Daily cap', align: 'right', render: (r) => r.daily_limit ?? '—' },
            { key: 'updated_at', header: 'Updated', render: (r) => <span className="text-xs tabular-nums text-[var(--muted)]">{formatDateTime(r.updated_at ?? r.created_at)}</span> },
          ]}
        />
      ) : null}

      {tab === 'sending_mode' ? (
        <DataTable
          rows={modes}
          loading={modesQ.isLoading}
          rowKey={(r, i) => r.area ?? r.id ?? i}
          searchable={false}
          emptyTitle="No sending mode config"
          columns={[
            { key: 'area', header: 'Area', render: (r) => <span className="font-medium capitalize">{r.area}</span> },
            { key: 'mode', header: 'Mode', render: (r) => <StatusBadge status={r.mode ?? 'draft_only'} /> },
            { key: 'new_people_a_day', header: 'New people / day', align: 'right', render: (r) => r.new_people_a_day ?? '—' },
          ]}
        />
      ) : null}

      {tab === 'do_not_contact' ? (
        <DataTable
          rows={suppressions}
          loading={suppQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No suppressed addresses or domains"
          columns={[
            { key: 'scope', header: 'Scope', render: (r) => <StatusBadge status={r.scope ?? 'email'} /> },
            { key: 'value', header: 'Address / Domain', render: (r) => <span className="font-mono text-xs">{r.value}</span> },
            { key: 'reason', header: 'Reason', render: (r) => r.reason ?? '—' },
            {
              key: 'lift',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    const reason = window.prompt('Reason to lift suppression:');
                    if (!reason) return;
                    await api.post(`/api/suppressions/${r.id}/lift`, { reason });
                    toast.success('Suppression lifted');
                    void qc.invalidateQueries({ queryKey: ['suppressions'] });
                  }}
                >
                  Lift
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      <SlideOver
        open={selectedId !== null}
        onClose={() => setSelectedId(null)}
        title={detailQ.data?.name ?? 'Campaign'}
        description={detailQ.data ? `Audience: ${detailQ.data.audience ?? 'sales'} · State: ${detailQ.data.state ?? 'draft'}` : undefined}
        width="xl"
      >
        {detailQ.data ? (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="primary" icon={<Play className="h-3.5 w-3.5" />} onClick={() => action.mutate({ id: detailQ.data.id, op: 'start' })}>
                Start
              </Button>
              <Button size="sm" variant="secondary" icon={<Pause className="h-3.5 w-3.5" />} onClick={() => action.mutate({ id: detailQ.data.id, op: 'pause', body: { reason: 'Paused by operator' } })}>
                Pause
              </Button>
              <Button size="sm" variant="secondary" onClick={() => action.mutate({ id: detailQ.data.id, op: 'resume' })}>
                Resume
              </Button>
              <Button size="sm" variant="secondary" icon={<Sparkles className="h-3.5 w-3.5" />} onClick={() => action.mutate({ id: detailQ.data.id, op: 'write' })}>
                Draft emails with AI
              </Button>
            </div>
            <Panel title="Recipients">
              {(detailQ.data.people ?? []).length === 0 ? (
                <p className="text-xs text-[var(--muted)]">No recipients enrolled yet.</p>
              ) : (
                <ul className="divide-y divide-[var(--border)] text-sm">
                  {(detailQ.data.people ?? []).slice(0, 50).map((p: any) => (
                    <li key={p.id} className="flex items-center justify-between py-2">
                      <div>
                        <div className="font-medium">{p.full_name ?? p.email}</div>
                        <div className="text-xs text-[var(--muted)]">{p.company_name ?? p.email}</div>
                      </div>
                      <StatusBadge status={p.state ?? 'queued'} />
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>
        ) : null}
      </SlideOver>

      <FormDrawer
        open={aiOpen}
        onClose={() => setAiOpen(false)}
        title="New AI campaign"
        description="Describe who to target and what to ask; AI finds companies and drafts personalized messages for approval."
        submitLabel="Create campaign"
        fields={[
          { name: 'who', label: 'Target companies / personas', required: true, placeholder: 'Defense drone integrators, autonomous UAV OEMs' },
          { name: 'places', label: 'Geographies', defaultValue: 'India', span: 1 },
          { name: 'how_many', label: 'Target count', type: 'number', defaultValue: 15, span: 1 },
          { name: 'audience', label: 'Audience', type: 'select', defaultValue: 'sales', options: ['sales', 'fundraising'], span: 1 },
          { name: 'messages', label: 'Messages per person', type: 'number', defaultValue: 3, span: 1 },
          { name: 'topic', label: 'Topic / Hook', required: true },
          { name: 'ask', label: 'Call to action', required: true, placeholder: '15-min technical demo next week' },
          { name: 'sender_name', label: 'Sender name', required: true },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/campaigns/with-ai', {
            ...vals,
            how_many: Number(vals.how_many || 15),
            messages: Number(vals.messages || 3),
            search: true,
            websites: [],
          });
          toast.success('AI campaign created');
          void qc.invalidateQueries({ queryKey: ['campaigns'] });
        }}
      />

      <FormDrawer
        open={suppressOpen}
        onClose={() => setSuppressOpen(false)}
        title="Add to Do Not Contact"
        submitLabel="Add suppression"
        fields={[
          { name: 'scope', label: 'Scope', type: 'select', defaultValue: 'email', options: ['email', 'domain'], span: 1 },
          { name: 'value', label: 'Email or domain', required: true, span: 1 },
          { name: 'reason', label: 'Reason', required: true },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/suppressions', vals);
          toast.success('Added to suppression list');
          void qc.invalidateQueries({ queryKey: ['suppressions'] });
        }}
      />
    </div>
  );
}
