import { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, Check, ExternalLink, Play, Sparkles, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime, getOperator } from '@/lib/api';

interface AgentInputField {
  name: string;
  label: string;
  pick?: string | null;
  options?: (string | number)[] | null;
  default?: string | number | null;
}

interface AgentToolInfo {
  name: string;
  what: string;
  writes: boolean;
}

interface RegistryAgent {
  key: string;
  title?: string;
  name?: string;
  group?: string;
  area?: string;
  what?: string;
  description?: string;
  inputs?: AgentInputField[];
  tools?: AgentToolInfo[];
  uses_model?: boolean;
  seconds?: number;
  can_run?: boolean;
}

interface ChoiceItem {
  id: number;
  label: string;
}

function humanizeOption(value: string | number): string {
  return String(value)
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function AgentsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'agents' | 'runs' | 'to_review' | 'finance_skills'>('agents');
  const [runAgent, setRunAgent] = useState<RegistryAgent | null>(null);
  const [formValues, setFormValues] = useState<Record<string, string>>({});
  const [choicesByField, setChoicesByField] = useState<Record<string, ChoiceItem[]>>({});
  const [loadingChoices, setLoadingChoices] = useState(false);
  const [choicesError, setChoicesError] = useState<string | null>(null);
  const [cfoRequest, setCfoRequest] = useState('');
  const [selectedRun, setSelectedRun] = useState<any | null>(null);

  const registryQ = useQuery({
    queryKey: ['agents-registry'],
    queryFn: () => api.get<any>('/api/agents/registry'),
    enabled: tab === 'agents',
  });
  const historyQ = useQuery({
    queryKey: ['agents-history', tab],
    queryFn: () =>
      api.get<any>('/api/agents/history', {
        limit: 100,
        ...(tab === 'to_review' ? { to_review: true } : {}),
      }),
    enabled: tab === 'runs' || tab === 'to_review',
  });
  const cfoRunsQ = useQuery({
    queryKey: ['cfo-runs'],
    queryFn: () => api.get<any>('/api/agents/runs', { limit: 30 }),
    enabled: tab === 'finance_skills',
  });

  // Load dynamic record choices whenever an agent drawer opens
  useEffect(() => {
    if (!runAgent) {
      setFormValues({});
      setChoicesByField({});
      setChoicesError(null);
      setLoadingChoices(false);
      return;
    }

    const fields = runAgent.inputs ?? [];
    const initial: Record<string, string> = {};
    for (const f of fields) {
      if (f.options && f.options.length > 0) {
        initial[f.name] = String(f.default ?? f.options[0]);
      } else if (!f.pick) {
        initial[f.name] = f.default !== undefined && f.default !== null ? String(f.default) : '';
      } else {
        initial[f.name] = '';
      }
    }
    setFormValues(initial);
    setChoicesByField({});
    setChoicesError(null);

    const pickFields = fields.filter((f) => Boolean(f.pick));
    if (pickFields.length === 0) return;

    let cancelled = false;
    setLoadingChoices(true);
    Promise.all(
      pickFields.map(async (f) => {
        const res = await api.get<{ items?: ChoiceItem[] }>(`/api/agents/choices/${f.pick}`);
        return [f.name, res?.items ?? []] as const;
      }),
    )
      .then((entries) => {
        if (cancelled) return;
        const map: Record<string, ChoiceItem[]> = {};
        const nextValues: Record<string, string> = { ...initial };
        for (const [name, items] of entries) {
          map[name] = items;
          if (items.length > 0) {
            nextValues[name] = String(items[0].id);
          }
        }
        setChoicesByField(map);
        setFormValues(nextValues);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const msg = err instanceof Error ? err.message : 'Failed to load selectable records';
        setChoicesError(msg);
      })
      .finally(() => {
        if (!cancelled) setLoadingChoices(false);
      });

    return () => {
      cancelled = true;
    };
  }, [runAgent]);

  const buildInputsPayload = (agent: RegistryAgent): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const f of agent.inputs ?? []) {
      const raw = formValues[f.name] ?? '';
      if (f.pick) {
        if (raw !== '') out[f.name] = Number(raw);
      } else if (f.options && f.options.length > 0) {
        const isNumeric = typeof f.options[0] === 'number';
        out[f.name] = isNumeric ? Number(raw) : raw;
      } else if (raw !== '') {
        out[f.name] = raw;
      }
    }
    return out;
  };

  const missingRequiredPick = (runAgent?.inputs ?? []).some(
    (f) => Boolean(f.pick) && !(formValues[f.name] ?? '').trim(),
  );

  const execAgent = useMutation({
    mutationFn: ({ agent, inputs }: { agent: RegistryAgent; inputs: Record<string, unknown> }) =>
      api.post<any>(`/api/agents/registry/${agent.key}/run`, { inputs }),
    onSuccess: (done) => {
      toast.success(`${runAgent?.title ?? runAgent?.key ?? 'Agent'} run completed`);
      setRunAgent(null);
      if (done) setSelectedRun(done);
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
  const modelReady = registryQ.data?.model_ready;

  return (
    <div>
      <PageHeader
        title="AI agents"
        description="Run specialized company agents with your permissions, review AI outputs before external use, and execute CFO financial skills."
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
        <div className="space-y-4">
          {modelReady === false ? (
            <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-900 dark:text-amber-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>
                No external LLM API key is active on this server, so writing agents will fall back to built-in templates. Configure Groq, xAI Grok, Gemini, or OpenAI in Settings.
              </span>
            </div>
          ) : null}

          <DataTable
            rows={unwrap(registryQ.data, 'agents')}
            loading={registryQ.isLoading}
            rowKey={(r: RegistryAgent, i) => r.key ?? i}
            emptyTitle="No AI agents registered"
            columns={[
              {
                key: 'title',
                header: 'Agent',
                sortable: true,
                render: (r: RegistryAgent) => (
                  <div>
                    <div className="font-medium">{r.title ?? r.name ?? r.key}</div>
                    <div className="font-mono text-[11px] text-[var(--muted)]">{r.key}</div>
                  </div>
                ),
              },
              {
                key: 'group',
                header: 'Area',
                render: (r: RegistryAgent) => (
                  <StatusBadge status={r.group ?? r.area ?? 'general'} tone="neutral" />
                ),
              },
              {
                key: 'what',
                header: 'Purpose',
                render: (r: RegistryAgent) => (
                  <div className="space-y-0.5">
                    <div className="text-xs text-[var(--muted)]">{r.what ?? r.description ?? '—'}</div>
                    {(r.inputs ?? []).length > 0 ? (
                      <div className="text-[11px] text-[var(--subtle)]">
                        Inputs: {(r.inputs ?? []).map((f) => f.label).join(', ')}
                      </div>
                    ) : null}
                  </div>
                ),
              },
              {
                key: 'run',
                header: '',
                align: 'right',
                render: (r: RegistryAgent) => (
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={r.can_run === false}
                    title={r.can_run === false ? 'Your role does not have permission to run this agent' : undefined}
                    icon={<Play className="h-3 w-3" />}
                    onClick={() => setRunAgent(r)}
                  >
                    Run
                  </Button>
                ),
              },
            ]}
          />
        </div>
      ) : null}

      {tab === 'runs' || tab === 'to_review' ? (
        <DataTable
          rows={unwrap(historyQ.data, 'runs')}
          loading={historyQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedRun(r)}
          emptyTitle={tab === 'to_review' ? 'No runs waiting for review' : 'No agent runs yet'}
          columns={[
            {
              key: 'agent',
              header: 'Agent',
              render: (r) => (
                <div>
                  <div className="font-medium">{r.title ?? r.agent_name ?? r.agent ?? r.agent_key}</div>
                  {r.error || r.result?.summary ? (
                    <div className="max-w-md truncate text-xs text-[var(--muted)]">
                      {r.error ?? r.result?.summary}
                    </div>
                  ) : null}
                </div>
              ),
            },
            {
              key: 'status',
              header: 'Status',
              render: (r) => {
                const st = r.state ?? r.status ?? r.review_status ?? 'completed';
                return (
                  <StatusBadge
                    status={st}
                    tone={st === 'failed' ? 'bad' : st === 'succeeded' ? 'ok' : 'neutral'}
                  />
                );
              },
            },
            {
              key: 'created_at',
              header: 'Run at',
              render: (r) => (
                <span className="text-xs tabular-nums text-[var(--muted)]">
                  {formatDateTime(r.created_at)}
                </span>
              ),
            },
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
                        await api.post(`/api/agents/history/${r.id}/review`, {
                          approve: true,
                          note: 'Approved by operator',
                        });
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
                        await api.post(`/api/agents/history/${r.id}/review`, {
                          approve: false,
                          note: 'Rejected by operator',
                        });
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
              {
                key: 'request',
                header: 'Request',
                render: (r) => <span className="font-medium">{r.request ?? r.skill ?? 'CFO run'}</span>,
              },
              {
                key: 'status',
                header: 'Status',
                render: (r) => <StatusBadge status={r.status ?? r.review_status ?? 'draft'} />,
              },
              { key: 'created_at', header: 'Run at', render: (r) => formatDateTime(r.created_at) },
            ]}
          />
        </div>
      ) : null}

      <SlideOver
        open={runAgent !== null}
        onClose={() => setRunAgent(null)}
        title={`Run ${runAgent?.title ?? runAgent?.name ?? runAgent?.key ?? 'agent'}`}
        description={runAgent?.what ?? runAgent?.description}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRunAgent(null)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={execAgent.isPending}
              disabled={loadingChoices || missingRequiredPick}
              icon={<Play className="h-3.5 w-3.5" />}
              onClick={() => {
                if (!runAgent) return;
                execAgent.mutate({
                  agent: runAgent,
                  inputs: buildInputsPayload(runAgent),
                });
              }}
            >
              Execute now
            </Button>
          </>
        }
      >
        <div className="space-y-4">
          {choicesError ? (
            <div className="rounded-md border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
              {choicesError}
            </div>
          ) : null}

          {(runAgent?.inputs ?? []).length === 0 ? (
            <p className="text-sm text-[var(--muted)]">
              This agent needs no target selection — it scans workspace records directly and saves its report in Run history.
            </p>
          ) : loadingChoices ? (
            <p className="text-sm text-[var(--muted)]">Loading available records…</p>
          ) : (
            <div className="space-y-3">
              {(runAgent?.inputs ?? []).map((field) => {
                const choices = choicesByField[field.name] ?? [];
                const val = formValues[field.name] ?? '';

                if (field.pick) {
                  return (
                    <div key={field.name} className="space-y-1">
                      <label className="block text-xs font-semibold text-[var(--ink)]">
                        {field.label}
                      </label>
                      {choices.length === 0 ? (
                        <div className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200">
                          No matching <strong>{field.label.toLowerCase()}</strong> records exist yet. Create one first before running this agent.
                        </div>
                      ) : (
                        <select
                          value={val}
                          onChange={(e) =>
                            setFormValues((prev) => ({ ...prev, [field.name]: e.target.value }))
                          }
                          className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
                        >
                          {choices.map((item) => (
                            <option key={item.id} value={String(item.id)}>
                              #{item.id} — {item.label || `Record ${item.id}`}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>
                  );
                }

                if (field.options && field.options.length > 0) {
                  return (
                    <div key={field.name} className="space-y-1">
                      <label className="block text-xs font-semibold text-[var(--ink)]">
                        {field.label}
                      </label>
                      <select
                        value={val}
                        onChange={(e) =>
                          setFormValues((prev) => ({ ...prev, [field.name]: e.target.value }))
                        }
                        className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
                      >
                        {field.options.map((opt) => (
                          <option key={String(opt)} value={String(opt)}>
                            {humanizeOption(opt)}
                          </option>
                        ))}
                      </select>
                    </div>
                  );
                }

                return (
                  <div key={field.name} className="space-y-1">
                    <label className="block text-xs font-semibold text-[var(--ink)]">
                      {field.label}
                    </label>
                    <input
                      type="text"
                      value={val}
                      onChange={(e) =>
                        setFormValues((prev) => ({ ...prev, [field.name]: e.target.value }))
                      }
                      placeholder={`Optional ${field.label.toLowerCase()}…`}
                      className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
                    />
                  </div>
                );
              })}
            </div>
          )}

          {(runAgent?.tools ?? []).length > 0 ? (
            <div className="rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] p-3 text-xs text-[var(--muted)]">
              <div className="mb-1 font-semibold text-[var(--ink)]">
                Allowed tools ({runAgent?.tools?.length}) · timeout {runAgent?.seconds ?? 60}s
              </div>
              <ul className="list-disc space-y-0.5 pl-4">
                {(runAgent?.tools ?? []).map((t) => (
                  <li key={t.name}>{t.what}</li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      </SlideOver>

      <SlideOver
        open={selectedRun !== null}
        onClose={() => setSelectedRun(null)}
        title={selectedRun?.title ?? selectedRun?.agent_name ?? selectedRun?.agent ?? 'Agent run output'}
        width="xl"
      >
        <div className="space-y-4">
          {selectedRun?.error ? (
            <div className="rounded-md border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-300">
              {selectedRun.error}
            </div>
          ) : null}

          {selectedRun?.result?.summary ? (
            <div className="rounded-md border border-[var(--border)] bg-[var(--surface-subtle)] p-3 text-sm text-[var(--ink)]">
              {selectedRun.result.summary}
            </div>
          ) : null}

          {Array.isArray(selectedRun?.result?.warnings) && selectedRun.result.warnings.length > 0 ? (
            <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-900 dark:text-amber-200">
              {selectedRun.result.warnings.map((w: string, i: number) => (
                <div key={i}>{w}</div>
              ))}
            </div>
          ) : null}

          {selectedRun?.result?.text || selectedRun?.output ? (
            <pre className="whitespace-pre-wrap rounded-md bg-[var(--canvas)] p-4 font-mono text-xs text-[var(--ink)]">
              {selectedRun?.result?.text ?? selectedRun?.output}
            </pre>
          ) : null}

          {Array.isArray(selectedRun?.result?.lines) && selectedRun.result.lines.length > 0 ? (
            <div className="space-y-1.5">
              <div className="text-xs font-semibold text-[var(--ink)]">Findings</div>
              <ul className="space-y-1.5">
                {selectedRun.result.lines.map((line: any, idx: number) => (
                  <li
                    key={idx}
                    className="flex items-start justify-between gap-2 rounded-md border border-[var(--border)] bg-[var(--canvas)] px-3 py-2 text-xs text-[var(--ink)]"
                  >
                    <span>{line.text}</span>
                    {typeof line.source === 'string' && /^https?:\/\//.test(line.source) ? (
                      <a
                        href={line.source}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex shrink-0 items-center gap-1 text-[var(--accent-ink)] underline"
                      >
                        source <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : !selectedRun?.result?.text && !selectedRun?.output ? (
            <pre className="whitespace-pre-wrap rounded-md bg-[var(--canvas)] p-4 font-mono text-xs text-[var(--ink)]">
              {JSON.stringify(selectedRun, null, 2)}
            </pre>
          ) : null}
        </div>
      </SlideOver>
    </div>
  );
}
