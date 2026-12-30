import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle2, Plus } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { ErrorBanner, PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatDateTime } from '@/lib/api';

const BOARD_STATES = ['backlog', 'ready', 'in_progress', 'blocked', 'review', 'completed'];

export function TasksPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'list' | 'board' | 'workload' | 'repeats'>('list');
  const [createOpen, setCreateOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [commentText, setCommentText] = useState('');

  const tasksQ = useQuery({
    queryKey: ['tasks-all'],
    queryFn: () => api.get<any>('/api/tasks', { include_closed: true, limit: 200 }),
  });
  const choicesQ = useQuery({
    queryKey: ['tasks-choices'],
    queryFn: () => api.get<any>('/api/tasks/choices').catch(() => ({})),
  });
  const workloadQ = useQuery({
    queryKey: ['tasks-workload'],
    queryFn: () => api.get<any>('/api/tasks/workload'),
    enabled: tab === 'workload',
  });
  const repeatsQ = useQuery({
    queryKey: ['tasks-repeats'],
    queryFn: () => api.get<any>('/api/tasks/repeats'),
    enabled: tab === 'repeats',
  });
  const detailQ = useQuery({
    queryKey: ['task-detail', selectedId],
    queryFn: () => api.get<any>(`/api/tasks/${selectedId}`),
    enabled: selectedId !== null,
  });

  const tasks = Array.isArray(tasksQ.data) ? tasksQ.data : (tasksQ.data?.items ?? tasksQ.data?.tasks ?? []);
  const people = choicesQ.data?.people ?? [];
  const teams = choicesQ.data?.teams ?? [];
  const projects = choicesQ.data?.projects ?? [];

  const updateState = useMutation({
    mutationFn: ({ id, state }: { id: number; state: string }) => api.patch(`/api/tasks/${id}`, { state }),
    onSuccess: () => {
      toast.success('Task updated');
      void qc.invalidateQueries({ queryKey: ['tasks-all'] });
      if (selectedId) void qc.invalidateQueries({ queryKey: ['task-detail', selectedId] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const addComment = useMutation({
    mutationFn: ({ id, text }: { id: number; text: string }) =>
      api.post(`/api/tasks/${id}/comments`, { text, tell: [] }),
    onSuccess: () => {
      setCommentText('');
      toast.success('Comment posted');
      if (selectedId) void qc.invalidateQueries({ queryKey: ['task-detail', selectedId] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const workloadRows = Array.isArray(workloadQ.data) ? workloadQ.data : (workloadQ.data?.people ?? workloadQ.data?.items ?? []);
  const repeatRows = Array.isArray(repeatsQ.data) ? repeatsQ.data : (repeatsQ.data?.items ?? repeatsQ.data?.repeats ?? []);

  return (
    <div>
      <PageHeader
        title="Task planner"
        description="Track company tasks across list, board, team workload, and recurring schedules."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
            New task
          </Button>
        }
        tabs={[
          { id: 'list', label: 'List', count: tasks.length },
          { id: 'board', label: 'Board' },
          { id: 'workload', label: 'Workload' },
          { id: 'repeats', label: 'Repeats' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tasksQ.error ? <ErrorBanner message={tasksQ.error.message} onRetry={() => void tasksQ.refetch()} /> : null}

      {tab === 'list' ? (
        <DataTable
          rows={tasks}
          loading={tasksQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          onRowClick={(r) => setSelectedId(r.id)}
          emptyTitle="No tasks yet"
          columns={[
            { key: 'title', header: 'Task', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'assignee_name', header: 'Assignee', render: (r) => r.assignee_name ?? r.assignee?.full_name ?? 'Unassigned' },
            { key: 'priority', header: 'Priority', sortable: true, render: (r) => <StatusBadge status={r.priority ?? 'medium'} /> },
            { key: 'state', header: 'State', sortable: true, render: (r) => <StatusBadge status={r.state ?? 'ready'} /> },
            { key: 'due_at', header: 'Due', sortable: true, render: (r) => <span className="tabular-nums text-xs">{formatDate(r.due_at ?? r.due_on)}</span> },
          ]}
        />
      ) : null}

      {tab === 'board' ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3 xl:grid-cols-6">
          {BOARD_STATES.map((st) => {
            const colTasks = tasks.filter((t: any) => (t.state ?? 'ready') === st);
            return (
              <div key={st} className="rounded-lg border border-[var(--border)] bg-[var(--surface-subtle)]/60 p-3">
                <div className="mb-3 flex items-center justify-between">
                  <StatusBadge status={st} />
                  <span className="text-xs text-[var(--subtle)] tabular-nums">{colTasks.length}</span>
                </div>
                <div className="space-y-2">
                  {colTasks.map((t: any) => (
                    <button
                      key={t.id}
                      type="button"
                      onClick={() => setSelectedId(t.id)}
                      className="w-full rounded-md border border-[var(--border)] bg-[var(--surface)] p-3 text-left transition-colors hover:border-[var(--accent)] cursor-pointer"
                    >
                      <div className="text-sm font-medium text-[var(--ink)]">{t.title}</div>
                      <div className="mt-1.5 flex items-center justify-between text-xs text-[var(--muted)]">
                        <span>{t.assignee_name ?? 'Unassigned'}</span>
                        <span className="tabular-nums">{formatDate(t.due_at)}</span>
                      </div>
                    </button>
                  ))}
                  {colTasks.length === 0 ? (
                    <div className="py-4 text-center text-xs text-[var(--subtle)]">Empty</div>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {tab === 'workload' ? (
        <DataTable
          rows={workloadRows}
          loading={workloadQ.isLoading}
          rowKey={(r, i) => r.user_id ?? r.id ?? i}
          emptyTitle="No workload data"
          columns={[
            { key: 'name', header: 'Person', render: (r) => <span className="font-medium">{r.full_name ?? r.name ?? '—'}</span> },
            { key: 'open', header: 'Open tasks', align: 'right', render: (r) => r.open_count ?? r.open ?? 0 },
            { key: 'hours', header: 'Estimated hrs', align: 'right', render: (r) => r.estimated_hours ?? r.hours ?? '0' },
            { key: 'capacity', header: 'Weekly capacity', align: 'right', render: (r) => r.weekly_hours ?? '—' },
          ]}
        />
      ) : null}

      {tab === 'repeats' ? (
        <DataTable
          rows={repeatRows}
          loading={repeatsQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No repeating tasks"
          columns={[
            { key: 'title', header: 'Title', render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'every', header: 'Cadence', render: (r) => r.every ?? '—' },
            { key: 'next_on', header: 'Next run', render: (r) => formatDate(r.next_on ?? r.first_on) },
            { key: 'is_active', header: 'Status', render: (r) => <StatusBadge status={r.is_active ? 'active' : 'paused'} /> },
          ]}
        />
      ) : null}

      <SlideOver
        open={selectedId !== null}
        onClose={() => setSelectedId(null)}
        title={detailQ.data?.title ?? 'Task details'}
        description={detailQ.data ? `State: ${detailQ.data.state ?? 'ready'} · Priority: ${detailQ.data.priority ?? 'medium'}` : undefined}
      >
        {detailQ.data ? (
          <div className="space-y-5">
            {detailQ.data.description ? (
              <p className="whitespace-pre-wrap text-sm text-[var(--muted)]">{detailQ.data.description}</p>
            ) : null}

            <div className="flex flex-wrap gap-2">
              {BOARD_STATES.map((st) => (
                <Button
                  key={st}
                  size="sm"
                  variant={detailQ.data.state === st ? 'primary' : 'secondary'}
                  icon={st === 'completed' ? <CheckCircle2 className="h-3.5 w-3.5" /> : undefined}
                  onClick={() => updateState.mutate({ id: detailQ.data.id, state: st })}
                >
                  {st.replace('_', ' ')}
                </Button>
              ))}
            </div>

            {Array.isArray(detailQ.data.checks) && detailQ.data.checks.length > 0 ? (
              <Panel title="Checklist">
                <ul className="space-y-2 text-sm">
                  {detailQ.data.checks.map((c: any) => (
                    <li key={c.id} className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={Boolean(c.done)}
                        onChange={async (e) => {
                          await api.put(`/api/tasks/${detailQ.data.id}/checks/${c.id}`, { done: e.target.checked });
                          void qc.invalidateQueries({ queryKey: ['task-detail', selectedId] });
                        }}
                        className="h-4 w-4 accent-[var(--accent)]"
                      />
                      <span className={c.done ? 'line-through text-[var(--subtle)]' : ''}>{c.text}</span>
                    </li>
                  ))}
                </ul>
              </Panel>
            ) : null}

            <Panel title="Comments">
              <div className="space-y-3">
                {(detailQ.data.comments ?? []).map((c: any) => (
                  <div key={c.id} className="rounded-md bg-[var(--canvas)] p-2.5 text-xs">
                    <div className="flex justify-between text-[var(--subtle)]">
                      <span className="font-medium text-[var(--ink)]">{c.author_name ?? c.author ?? 'User'}</span>
                      <span>{formatDateTime(c.created_at)}</span>
                    </div>
                    <p className="mt-1 text-[var(--muted)]">{c.text}</p>
                  </div>
                ))}
                <div className="flex gap-2">
                  <input
                    value={commentText}
                    onChange={(e) => setCommentText(e.target.value)}
                    placeholder="Add a comment…"
                    className="h-8 flex-1 rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-2.5 text-xs text-[var(--ink)]"
                  />
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!commentText.trim()}
                    onClick={() => addComment.mutate({ id: detailQ.data.id, text: commentText.trim() })}
                  >
                    Post
                  </Button>
                </div>
              </div>
            </Panel>
          </div>
        ) : (
          <div className="text-xs text-[var(--muted)]">Loading task…</div>
        )}
      </SlideOver>

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create task"
        submitLabel="Create task"
        fields={[
          { name: 'title', label: 'Title', required: true },
          { name: 'description', label: 'Description', type: 'textarea' },
          { name: 'priority', label: 'Priority', type: 'select', defaultValue: 'medium', options: ['low', 'medium', 'high', 'critical'], span: 1 },
          { name: 'due_at', label: 'Due date', type: 'date', span: 1 },
          { name: 'assignee_id', label: 'Assignee', type: 'select', options: people.map((p: any) => ({ value: String(p.id), label: p.full_name ?? p.name })), span: 1 },
          { name: 'team_id', label: 'Team', type: 'select', options: teams.map((t: any) => ({ value: String(t.id), label: t.name })), span: 1 },
          { name: 'project_id', label: 'Project', type: 'select', options: projects.map((p: any) => ({ value: String(p.id), label: p.name })) },
          { name: 'estimate_hours', label: 'Estimate (hours)', type: 'number', span: 1 },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/tasks', {
            title: vals.title,
            description: vals.description || undefined,
            priority: vals.priority || 'medium',
            due_at: vals.due_at || undefined,
            assignee_id: vals.assignee_id ? Number(vals.assignee_id) : undefined,
            team_id: vals.team_id ? Number(vals.team_id) : undefined,
            project_id: vals.project_id ? Number(vals.project_id) : undefined,
            estimate_hours: vals.estimate_hours ? Number(vals.estimate_hours) : undefined,
            labels: [],
            checks: [],
          });
          toast.success('Task created');
          void qc.invalidateQueries({ queryKey: ['tasks-all'] });
        }}
      />
    </div>
  );
}
