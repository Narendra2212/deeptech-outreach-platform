import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, CheckCheck, Plus, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { ErrorBanner, PageHeader, Panel, StatStrip } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatDateTime } from '@/lib/api';

export function InboxPage() {
  const qc = useQueryClient();
  const [tab, setTab] = useState<'approvals' | 'tasks' | 'notifications'>('approvals');
  const [newTaskOpen, setNewTaskOpen] = useState(false);

  const approvalsQ = useQuery({
    queryKey: ['approvals'],
    queryFn: () => api.get<any>('/api/approvals'),
  });
  const tasksQ = useQuery({
    queryKey: ['inbox-tasks'],
    queryFn: () => api.get<any>('/api/tasks'),
  });
  const nextQ = useQuery({
    queryKey: ['tasks-next'],
    queryFn: () => api.get<any>('/api/tasks/next').catch(() => null),
  });
  const notifQ = useQuery({
    queryKey: ['notifications'],
    queryFn: () => api.get<any>('/api/notifications'),
  });
  const peopleQ = useQuery({
    queryKey: ['people'],
    queryFn: () => api.get<any>('/api/people').catch(() => []),
  });

  const approvals = Array.isArray(approvalsQ.data) ? approvalsQ.data : (approvalsQ.data?.items ?? approvalsQ.data?.approvals ?? []);
  const tasks = Array.isArray(tasksQ.data) ? tasksQ.data : (tasksQ.data?.items ?? tasksQ.data?.tasks ?? []);
  const notifications = Array.isArray(notifQ.data) ? notifQ.data : (notifQ.data?.items ?? notifQ.data?.notifications ?? []);
  const people = Array.isArray(peopleQ.data) ? peopleQ.data : (peopleQ.data?.items ?? peopleQ.data?.people ?? []);

  const decideApproval = useMutation({
    mutationFn: ({ id, approve, reason }: { id: number; approve: boolean; reason?: string }) =>
      api.post(`/api/approvals/${id}/decision`, approve ? { approve: true } : { approve: false, reason: reason || 'Rejected' }),
    onSuccess: (_, vars) => {
      toast.success(vars.approve ? 'Approved' : 'Rejected');
      void qc.invalidateQueries({ queryKey: ['approvals'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const completeTask = useMutation({
    mutationFn: (id: number) => api.patch(`/api/tasks/${id}`, { state: 'completed' }),
    onSuccess: () => {
      toast.success('Task completed');
      void qc.invalidateQueries({ queryKey: ['inbox-tasks'] });
      void qc.invalidateQueries({ queryKey: ['tasks-next'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const markRead = useMutation({
    mutationFn: () => api.post('/api/notifications/read', {}),
    onSuccess: () => {
      toast.success('Notifications marked read');
      void qc.invalidateQueries({ queryKey: ['notifications'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const pendingApprovals = approvals.filter((a: any) => !a.state || a.state === 'pending' || a.state === 'under_review');
  const unreadNotifs = notifications.filter((n: any) => !n.read_at && !n.is_read);

  return (
    <div>
      <PageHeader
        title="Tasks & follow-ups"
        description="Pending human approvals, open follow-up tasks, and system notifications."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setNewTaskOpen(true)}>
            New task
          </Button>
        }
        tabs={[
          { id: 'approvals', label: 'Approvals', count: pendingApprovals.length },
          { id: 'tasks', label: 'Open tasks', count: tasks.length },
          { id: 'notifications', label: 'Notifications', count: unreadNotifs.length },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      <StatStrip
        items={[
          { label: 'Pending approvals', value: pendingApprovals.length, tone: pendingApprovals.length > 0 ? 'warn' : 'ok' },
          { label: 'Open tasks', value: tasks.length },
          { label: 'Unread alerts', value: unreadNotifs.length },
          { label: 'Next up', value: nextQ.data?.title ?? 'All caught up' },
        ]}
      />

      {tab === 'approvals' ? (
        approvalsQ.error ? (
          <ErrorBanner message={approvalsQ.error.message} onRetry={() => void approvalsQ.refetch()} />
        ) : (
          <DataTable
            rows={approvals}
            loading={approvalsQ.isLoading}
            rowKey={(r, i) => r.id ?? i}
            emptyTitle="No pending approvals"
            emptyDescription="Drafts, payments, and outbound campaigns requiring sign-off appear here."
            columns={[
              { key: 'action', header: 'Action', sortable: true, render: (r) => <span className="font-medium">{r.action ?? r.kind ?? '—'}</span> },
              { key: 'summary', header: 'Summary', render: (r) => <span className="text-[var(--muted)]">{r.summary ?? r.subject ?? r.title ?? '—'}</span> },
              { key: 'requested_by', header: 'Requested by', render: (r) => r.requested_by ?? r.actor ?? '—' },
              { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'pending'} /> },
              { key: 'created_at', header: 'Created', render: (r) => <span className="tabular-nums text-xs text-[var(--muted)]">{formatDateTime(r.created_at)}</span> },
              {
                key: 'actions',
                header: '',
                align: 'right',
                render: (r) =>
                  r.state === 'pending' || !r.state ? (
                    <div className="inline-flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                      <Button
                        size="sm"
                        variant="primary"
                        icon={<Check className="h-3.5 w-3.5" />}
                        onClick={() => decideApproval.mutate({ id: r.id, approve: true })}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="danger"
                        icon={<X className="h-3.5 w-3.5" />}
                        onClick={() => {
                          const reason = window.prompt('Reason for rejection:');
                          if (reason !== null) decideApproval.mutate({ id: r.id, approve: false, reason });
                        }}
                      >
                        Reject
                      </Button>
                    </div>
                  ) : null,
              },
            ]}
          />
        )
      ) : null}

      {tab === 'tasks' ? (
        <DataTable
          rows={tasks}
          loading={tasksQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No open tasks"
          emptyDescription="Create a task or check the full Task planner."
          columns={[
            { key: 'title', header: 'Task', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
            { key: 'priority', header: 'Priority', render: (r) => <StatusBadge status={r.priority ?? 'medium'} /> },
            { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'ready'} /> },
            { key: 'due_at', header: 'Due', render: (r) => <span className="tabular-nums text-xs">{formatDate(r.due_at ?? r.due_on)}</span> },
            {
              key: 'done',
              header: '',
              align: 'right',
              render: (r) =>
                r.state !== 'completed' ? (
                  <Button size="sm" variant="secondary" onClick={() => completeTask.mutate(r.id)}>
                    Mark done
                  </Button>
                ) : null,
            },
          ]}
        />
      ) : null}

      {tab === 'notifications' ? (
        <Panel
          title="Notifications"
          actions={
            unreadNotifs.length > 0 ? (
              <Button size="sm" variant="secondary" icon={<CheckCheck className="h-3.5 w-3.5" />} onClick={() => markRead.mutate()}>
                Mark all read
              </Button>
            ) : null
          }
          noPadding
        >
          <div className="divide-y divide-[var(--border)]">
            {notifications.length === 0 ? (
              <div className="px-4 py-8 text-center text-xs text-[var(--muted)]">No notifications.</div>
            ) : (
              notifications.map((n: any, idx: number) => (
                <div key={n.id ?? idx} className="flex items-start justify-between gap-4 px-4 py-3">
                  <div>
                    <div className="text-sm font-medium text-[var(--ink)]">{n.title ?? n.message ?? n.text ?? 'Notification'}</div>
                    {n.body ? <div className="mt-0.5 text-xs text-[var(--muted)]">{n.body}</div> : null}
                  </div>
                  <span className="shrink-0 text-xs tabular-nums text-[var(--subtle)]">{formatDateTime(n.created_at)}</span>
                </div>
              ))
            )}
          </div>
        </Panel>
      ) : null}

      <FormDrawer
        open={newTaskOpen}
        onClose={() => setNewTaskOpen(false)}
        title="New task"
        submitLabel="Create task"
        fields={[
          { name: 'title', label: 'Title', required: true, placeholder: 'Follow up with investor / vendor' },
          { name: 'description', label: 'Description', type: 'textarea' },
          {
            name: 'priority',
            label: 'Priority',
            type: 'select',
            defaultValue: 'medium',
            options: ['low', 'medium', 'high', 'critical'],
            span: 1,
          },
          { name: 'due_at', label: 'Due date', type: 'date', span: 1 },
          {
            name: 'assignee_id',
            label: 'Assignee',
            type: 'select',
            options: people.map((p: any) => ({ value: String(p.id), label: p.full_name ?? p.name ?? p.email })),
          },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/tasks', {
            title: vals.title,
            description: vals.description || undefined,
            priority: vals.priority || 'medium',
            due_at: vals.due_at || undefined,
            assignee_id: vals.assignee_id ? Number(vals.assignee_id) : undefined,
            labels: [],
            checks: [],
          });
          toast.success('Task created');
          void qc.invalidateQueries({ queryKey: ['inbox-tasks'] });
        }}
      />
    </div>
  );
}
