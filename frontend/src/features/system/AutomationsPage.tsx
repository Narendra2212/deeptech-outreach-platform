import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Play, Power, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';

export function AutomationsPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'jobs' | 'rules' | 'history' | 'problems'>('jobs');

  const jobsQ = useQuery({
    queryKey: ['automations-jobs'],
    queryFn: () => api.get<any>('/api/automations'),
    enabled: tab === 'jobs',
  });
  const rulesQ = useQuery({
    queryKey: ['workflows-rules'],
    queryFn: () => api.get<any>('/api/workflows'),
    enabled: tab === 'rules',
  });
  const runsQ = useQuery({
    queryKey: ['automations-runs', tab],
    queryFn: () => api.get<any>('/api/automations/runs', { limit: 100, ...(tab === 'problems' ? { state: 'gave_up' } : {}) }),
    enabled: tab === 'history' || tab === 'problems',
  });

  const runJob = useMutation({
    mutationFn: ({ key, dry_run }: { key: string; dry_run?: boolean }) =>
      api.post(`/api/automations/${key}/run`, dry_run ? { dry_run: true } : {}),
    onSuccess: (_, v) => {
      toast.success(v.dry_run ? `Dry-run queued for ${v.key}` : `Job ${v.key} queued`);
      void qc.invalidateQueries({ queryKey: ['automations-runs'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const toggleJob = useMutation({
    mutationFn: ({ key, is_enabled }: { key: string; is_enabled: boolean }) =>
      api.patch(`/api/automations/${key}`, { is_enabled }),
    onSuccess: () => {
      toast.success('Schedule updated');
      void qc.invalidateQueries({ queryKey: ['automations-jobs'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const unwrap = (d: any, k: string) => (Array.isArray(d) ? d : (d?.[k] ?? d?.items ?? []));

  return (
    <div>
      <PageHeader
        title="Automation centre"
        description="Scheduled background jobs, dry-run rehearsals, workflow rules, and failed run recovery."
        tabs={[
          { id: 'jobs', label: 'Scheduled jobs' },
          { id: 'rules', label: 'Workflow rules' },
          { id: 'history', label: 'Run history' },
          { id: 'problems', label: 'Problems' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'jobs' ? (
        <DataTable
          rows={unwrap(jobsQ.data, 'jobs')}
          loading={jobsQ.isLoading}
          rowKey={(r, i) => r.key ?? i}
          emptyTitle="No scheduled jobs"
          columns={[
            { key: 'name', header: 'Job', sortable: true, render: (r) => <span className="font-medium">{r.title ?? r.name ?? r.key}</span> },
            { key: 'schedule', header: 'Cron', render: (r) => <span className="font-mono text-xs text-[var(--muted)]">{r.schedule ?? 'manual'}</span> },
            { key: 'is_enabled', header: 'State', render: (r) => <StatusBadge status={r.is_enabled ? 'enabled' : 'paused'} /> },
            { key: 'last_run_at', header: 'Last run', render: (r) => <span className="text-xs tabular-nums text-[var(--muted)]">{formatDateTime(r.last_run?.started_at ?? r.last_run_at)}</span> },
            {
              key: 'actions',
              header: '',
              align: 'right',
              render: (r) => (
                <div className="inline-flex gap-1.5">
                  <Button size="sm" variant="ghost" onClick={() => runJob.mutate({ key: r.key, dry_run: true })}>
                    Dry run
                  </Button>
                  <Button size="sm" variant="secondary" icon={<Play className="h-3 w-3" />} onClick={() => runJob.mutate({ key: r.key })}>
                    Run
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Power className="h-3 w-3" />}
                    onClick={() => toggleJob.mutate({ key: r.key, is_enabled: !r.is_enabled })}
                  >
                    {r.is_enabled ? 'Pause' : 'Enable'}
                  </Button>
                </div>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'rules' ? (
        <DataTable
          rows={unwrap(rulesQ.data, 'rules')}
          loading={rulesQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No workflow rules configured"
          columns={[
            { key: 'name', header: 'Rule', render: (r) => <span className="font-medium">{r.name}</span> },
            { key: 'trigger', header: 'Trigger', render: (r) => <span className="font-mono text-xs">{r.trigger}</span> },
            { key: 'is_enabled', header: 'Status', render: (r) => <StatusBadge status={r.is_enabled ? 'enabled' : 'paused'} /> },
          ]}
        />
      ) : null}

      {tab === 'history' || tab === 'problems' ? (
        <DataTable
          rows={unwrap(runsQ.data, 'runs')}
          loading={runsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle={tab === 'problems' ? 'No failed jobs' : 'No job runs yet'}
          columns={[
            { key: 'job', header: 'Job', render: (r) => <span className="font-mono text-xs font-medium">{r.job_key ?? r.job}</span> },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'queued'} /> },
            { key: 'started_at', header: 'Started', render: (r) => <span className="text-xs tabular-nums">{formatDateTime(r.started_at ?? r.created_at)}</span> },
            { key: 'error', header: 'Summary / Error', render: (r) => <span className="text-xs text-[var(--muted)]">{r.error ?? r.summary ?? '—'}</span> },
            {
              key: 'retry',
              header: '',
              align: 'right',
              render: (r) =>
                tab === 'problems' ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<RefreshCw className="h-3 w-3" />}
                    onClick={async () => {
                      await api.post(`/api/automations/runs/${r.id}/again`, {});
                      toast.success('Run retried');
                      void qc.invalidateQueries({ queryKey: ['automations-runs'] });
                    }}
                  >
                    Retry
                  </Button>
                ) : null,
            },
          ]}
        />
      ) : null}
    </div>
  );
}
