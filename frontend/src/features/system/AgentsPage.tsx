import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Play, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime, getOperator } from '@/lib/api';

export function AgentsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'agents' | 'runs' | 'to_review' | 'finance_skills'>('agents');
  const [runAgent, setRunAgent] = useState<any | null>(null);
  const [cfoRequest, setCfoRequest] = useState('');
  const [selectedRun, setSelectedRun] = useState<any | null>(null);

  const registryQ = useQuery({
    queryKey: ['agents-registry'],
    queryFn: () => api.get<any>('/api/agents/registry'),
    enabled: tab === 'agents',
  });
  const historyQ = useQuery({
    queryKey: ['agents-history', tab],
    queryFn: () => api.get<any>('/api/agents/history', { limit: 100, ...(tab === 'to_review' ? { to_review: true } : {}) }),
    enabled: tab === 'runs' || tab === 'to_review',
  });
  const cfoRunsQ = useQuery({
    queryKey: ['cfo-runs'],
    queryFn: () => api.get<any>('/api/agents/runs', { limit: 30 }),
    enabled: tab === 'finance_skills',
  });

  const execAgent = useMutation({
    mutationFn: (key: string) => api.post(`/api/agents/registry/${key}/run`, { inputs: {} }),
    onSuccess: () => {
      toast.success('Agent run completed');
      setRunAgent(null);
      void qc.invalidateQueries({ queryKey: ['agents-history'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const runCfo = useMutation({
    mutationFn: () =>
      api.post('/api/agents/cfo/run', {
        request: cfoRequest.trim(),
        actor: getOperator(),
        opening_cash: sessionStorage.getItem('aerora.openingCash') || null,
        skill: null,
        for_external_use: false,
      }),
    onSuccess: () => {
      setCfoRequest('');
      toast.success('CFO analysis complete');
      void qc.invalidateQueries({ queryKey: ['cfo-runs'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="AI agents"
        description="Run specialized company agents, review AI outputs before external use, and execute CFO financial skills."
        tabs={[
          { id: 'agents', label: 'Agent registry' },
          { id: 'runs', label: 'Run history' },
          { id: 'to_review', label: 'Needs review' },
          { id: 'finance_skills', label: 'CFO finance skills' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'agents' ? (
        <DataTable
          rows={unwrap(registryQ.data, 'agents')}
          loading={registryQ.isLoading}
          rowKey={(r, i) => r.key ?? i}
          emptyTitle="No AI agents registered"
          columns={[
            { key: 'name', header: 'Agent', sortable: true, render: (r) => <span className="font-medium">{r.name ?? r.key}</span> },
            { key: 'area', header: 'Area', render: (r) => <StatusBadge status={r.area ?? 'general'} tone="neutral" /> },
            { key: 'description', header: 'Purpose', render: (r) => <span className="text-xs text-[var(--muted)]">{r.description ?? '—'}</span> },
            {
              key: 'run',
              header: '',
              align: 'right',
              render: (r) => (
                <Button size="sm" variant="primary" icon={<Play className="h-3 w-3" />} onClick={() => setRunAgent(r)}>
                  Run
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'runs' || tab === 'to_review' ? (
        <DataTable
          rows={unwrap(historyQ.data, 'runs')}
          loading={historyQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedRun(r)}
          emptyTitle={tab === 'to_review' ? 'No runs waiting for review' : 'No agent runs yet'}
          columns={[
            { key: 'agent', header: 'Agent', render: (r) => <span className="font-medium">{r.agent_name ?? r.agent ?? r.agent_key}</span> },
            { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? r.review_status ?? 'completed'} /> },
            { key: 'created_at', header: 'Run at', render: (r) => <span className="text-xs tabular-nums text-[var(--muted)]">{formatDateTime(r.created_at)}</span> },
            {
              key: 'review',
              header: '',
              align: 'right',
              render: (r) =>
                tab === 'to_review' ? (
                  <div className="inline-flex gap-1.5" onClick={(e) => e.stopPropagation()}>
                    <Button
                      size="sm"
                      variant="primary"
                      icon={<Check className="h-3 w-3" />}
                      onClick={async () => {
                        await api.post(`/api/agents/history/${r.id}/review`, { approve: true, note: 'Approved' });
                        toast.success('Run approved');
                        void qc.invalidateQueries({ queryKey: ['agents-history'] });
                      }}
                    >
                      Approve
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<X className="h-3 w-3" />}
                      onClick={async () => {
                        await api.post(`/api/agents/history/${r.id}/review`, { approve: false, note: 'Rejected' });
                        toast.success('Run rejected');
                        void qc.invalidateQueries({ queryKey: ['agents-history'] });
                      }}
                    >
                      Reject
                    </Button>
                  </div>
                ) : null,
            },
          ]}
        />
      ) : null}

      {tab === 'finance_skills' ? (
        <div className="space-y-4">
          <Panel title="Ask CFO Agent">
            <div className="flex gap-2">
              <input
                value={cfoRequest}
                onChange={(e) => setCfoRequest(e.target.value)}
                placeholder="e.g., Summarize cash runway and burn variance over the last 3 months…"
                className="h-9 flex-1 rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
              />
              <Button
                variant="primary"
                loading={runCfo.isPending}
                disabled={!cfoRequest.trim()}
                icon={<Sparkles className="h-3.5 w-3.5" />}
                onClick={() => runCfo.mutate()}
              >
                Run CFO
              </Button>
            </div>
          </Panel>
          <DataTable
            rows={unwrap(cfoRunsQ.data, 'runs')}
            loading={cfoRunsQ.isLoading}
            rowKey={(r, i) => r.id ?? i}
            onRowClick={(r) => setSelectedRun(r)}
            emptyTitle="No CFO runs yet"
            columns={[
              { key: 'request', header: 'Request', render: (r) => <span className="font-medium">{r.request ?? r.skill ?? 'CFO run'}</span> },
              { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? r.review_status ?? 'draft'} /> },
              { key: 'created_at', header: 'Run at', render: (r) => formatDateTime(r.created_at) },
            ]}
          />
        </div>
      ) : null}

      <SlideOver
        open={runAgent !== null}
        onClose={() => setRunAgent(null)}
        title={`Run ${runAgent?.name ?? runAgent?.key ?? 'agent'}`}
        description={runAgent?.description}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRunAgent(null)}>Cancel</Button>
            <Button
              variant="primary"
              loading={execAgent.isPending}
              icon={<Play className="h-3.5 w-3.5" />}
              onClick={() => runAgent && execAgent.mutate(runAgent.key)}
            >
              Execute now
            </Button>
          </>
        }
      >
        <p className="text-sm text-[var(--muted)]">
          This executes the agent with default workspace inputs and saves the output in Run history for human review.
        </p>
      </SlideOver>

      <SlideOver
        open={selectedRun !== null}
        onClose={() => setSelectedRun(null)}
        title={selectedRun?.agent_name ?? selectedRun?.agent ?? 'Agent run output'}
        width="xl"
      >
        <pre className="whitespace-pre-wrap rounded-md bg-[var(--canvas)] p-4 font-mono text-xs text-[var(--ink)]">
          {selectedRun?.output ?? selectedRun?.result ?? JSON.stringify(selectedRun, null, 2)}
        </pre>
      </SlideOver>
    </div>
  );
}
