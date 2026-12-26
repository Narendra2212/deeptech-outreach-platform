import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  ArrowRight,
  Bot,
  Briefcase,
  Calendar,
  Check,
  CheckCircle2,
  Mail,
  RefreshCw,
  Settings,
  TrendingUp,
  X,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { ErrorBanner, Panel, TableSkeleton } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { cn } from '@/lib/cn';
import { resolveBackendLink } from '@/lib/navigation';

interface OverviewTile {
  group: string;
  label: string;
  value: string | number;
  sub?: string;
  link?: string;
  alert?: boolean;
}

interface OverviewPayload {
  as_of?: string;
  tiles?: OverviewTile[];
}

const GROUP_ORDER = ['Today', 'Fundraising', 'Customers', 'Campaigns', 'Company', 'Marketing', 'Compliance'];

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) return 'Good morning';
  if (h < 17) return 'Good afternoon';
  return 'Good evening';
}

export function OverviewPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { user, readiness } = useAuth();

  const overviewQ = useQuery({
    queryKey: ['overview'],
    queryFn: () => api.get<OverviewPayload>('/api/overview'),
  });

  const approvalsQ = useQuery({
    queryKey: ['approvals'],
    queryFn: () => api.get<any>('/api/approvals').catch(() => []),
  });

  const meetingsQ = useQuery({
    queryKey: ['meetings', false],
    queryFn: () => api.get<any>('/api/meetings', { everything: false }).catch(() => []),
  });

  const decideApproval = useMutation({
    mutationFn: ({ id, approve, reason }: { id: number; approve: boolean; reason?: string }) =>
      api.post(`/api/approvals/${id}/decision`, approve ? { approve: true } : { approve: false, reason: reason || 'Rejected' }),
    onSuccess: (_, v) => {
      toast.success(v.approve ? 'Approved' : 'Rejected');
      void qc.invalidateQueries({ queryKey: ['approvals'] });
      void qc.invalidateQueries({ queryKey: ['overview'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const tiles: OverviewTile[] = overviewQ.data?.tiles ?? [];
  const alertTiles = tiles.filter((t) => t.alert);

  const rawApprovals = Array.isArray(approvalsQ.data)
    ? approvalsQ.data
    : (approvalsQ.data?.items ?? approvalsQ.data?.approvals ?? []);
  const pendingApprovals = rawApprovals.filter((a: any) => !a.state || a.state === 'pending' || a.state === 'under_review');

  const upcomingMeetings = (
    Array.isArray(meetingsQ.data) ? meetingsQ.data : (meetingsQ.data?.meetings ?? meetingsQ.data?.items ?? [])
  ).slice(0, 4);

  const features = readiness?.features ?? [];
  const readyCount = features.filter((f) => f.ready).length;
  const missingFeatures = features.filter((f) => !f.ready);

  const orderedGroups = [
    ...new Set([...GROUP_ORDER, ...tiles.map((t) => t.group)]),
  ].filter((g) => tiles.some((t) => t.group === g));

  const firstName = (user?.full_name ?? user?.name ?? 'there').split(' ')[0];

  const quickActions = [
    { label: 'Sales CRM', hint: 'Leads & deals', icon: Briefcase, to: '/growth/sales' },
    { label: 'AI Campaigns', hint: 'Find & draft mail', icon: Mail, to: '/growth/campaigns' },
    { label: 'Fundraising', hint: 'Rounds & investors', icon: TrendingUp, to: '/capital/fundraising' },
    { label: 'AI Agents', hint: 'Run & review', icon: Bot, to: '/automation/agents' },
  ];

  return (
    <div className="space-y-6">
      {/* Header + Live Refresh */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-[-0.025em] text-[var(--ink)]">
            {greeting()}, {firstName}
          </h1>
          <p className="mt-1 text-sm text-[var(--muted)]">
            Here is what needs your decision today and how every active pipeline is moving.
            {overviewQ.data?.as_of ? (
              <span className="ml-2 text-xs text-[var(--subtle)] tabular-nums">
                Updated {formatDateTime(overviewQ.data.as_of)} UTC
              </span>
            ) : null}
          </p>
        </div>
        <Button
          variant="secondary"
          size="sm"
          loading={overviewQ.isFetching}
          icon={<RefreshCw className="h-3.5 w-3.5" />}
          onClick={() => {
            void overviewQ.refetch();
            void approvalsQ.refetch();
            void meetingsQ.refetch();
          }}
        >
          Refresh
        </Button>
      </div>

      {/* Quick Workflow Launchers */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {quickActions.map((act) => {
          const Icon = act.icon;
          return (
            <button
              key={act.label}
              type="button"
              onClick={() => navigate(act.to)}
              className="group flex items-center justify-between gap-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-left transition-colors hover:border-[var(--accent)] hover:bg-[var(--surface-hover)] cursor-pointer"
            >
              <div className="flex items-center gap-3 min-w-0">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-[var(--accent-soft)] text-[var(--accent-ink)]">
                  <Icon className="h-4 w-4" />
                </span>
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-[var(--ink)]">{act.label}</div>
                  <div className="truncate text-xs text-[var(--subtle)]">{act.hint}</div>
                </div>
              </div>
              <ArrowRight className="h-4 w-4 shrink-0 text-[var(--subtle)] transition-transform group-hover:translate-x-0.5 group-hover:text-[var(--accent-ink)]" />
            </button>
          );
        })}
      </div>

      {/* Top Priority Split: Decisions / Alerts + Upcoming Schedule & Setup Health */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <Panel
          className="lg:col-span-2"
          title="Needs your attention"
          description="Pending approvals and flagged alerts across the platform"
          actions={
            <Button size="sm" variant="ghost" onClick={() => navigate('/work/inbox')}>
              Open Inbox
            </Button>
          }
          noPadding
        >
          {pendingApprovals.length === 0 && alertTiles.length === 0 ? (
            <div className="flex items-center gap-3 px-5 py-7 text-sm text-[var(--muted)]">
              <CheckCircle2 className="h-5 w-5 text-[var(--ok-ink)] shrink-0" />
              <div>
                <div className="font-medium text-[var(--ink)]">All clear right now</div>
                <div className="text-xs text-[var(--subtle)]">
                  No pending approvals, overdue blockers, or failed automations require action.
                </div>
              </div>
            </div>
          ) : (
            <div className="divide-y divide-[var(--border)]">
              {pendingApprovals.slice(0, 5).map((item: any) => (
                <div key={`appr-${item.id}`} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <StatusBadge status="approval" tone="warn" />
                      <span className="truncate text-sm font-medium text-[var(--ink)]">
                        {item.summary ?? item.action ?? item.kind ?? `Request #${item.id}`}
                      </span>
                    </div>
                    <div className="mt-0.5 text-xs text-[var(--subtle)]">
                      Requested by {item.requested_by ?? item.actor ?? 'system'} · {formatDateTime(item.created_at)}
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      variant="primary"
                      icon={<Check className="h-3.5 w-3.5" />}
                      onClick={() => decideApproval.mutate({ id: item.id, approve: true })}
                    >
                      Approve
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      icon={<X className="h-3.5 w-3.5" />}
                      onClick={() => decideApproval.mutate({ id: item.id, approve: false, reason: 'Rejected from Command' })}
                    >
                      Reject
                    </Button>
                  </div>
                </div>
              ))}

              {alertTiles.map((t) => (
                <button
                  key={`alert-${t.group}-${t.label}`}
                  type="button"
                  onClick={() => navigate(resolveBackendLink(t.link))}
                  className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left hover:bg-[var(--surface-hover)] cursor-pointer"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <AlertCircle className="h-4 w-4 shrink-0 text-[var(--bad-ink)]" />
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium text-[var(--ink)]">{t.label}</div>
                      {t.sub ? <div className="text-xs text-[var(--muted)]">{t.sub}</div> : null}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span className="text-sm font-semibold tabular-nums text-[var(--bad-ink)]">{String(t.value)}</span>
                    <ArrowRight className="h-3.5 w-3.5 text-[var(--subtle)]" />
                  </div>
                </button>
              ))}
            </div>
          )}
        </Panel>

        <div className="space-y-4">
          {/* Integration Setup Readiness */}
          {features.length > 0 ? (
            <Panel
              title="System readiness"
              description={`${readyCount} of ${features.length} live integrations configured`}
              actions={
                <Button size="sm" variant="ghost" icon={<Settings className="h-3.5 w-3.5" />} onClick={() => navigate('/system/settings')}>
                  Setup
                </Button>
              }
            >
              <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--surface-subtle)]">
                <div
                  className="h-full rounded-full bg-[var(--accent)] transition-all"
                  style={{ width: `${Math.round((readyCount / Math.max(1, features.length)) * 100)}%` }}
                />
              </div>
              {missingFeatures.length > 0 ? (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {missingFeatures.slice(0, 6).map((f) => (
                    <button
                      key={f.key}
                      type="button"
                      onClick={() => navigate('/system/settings')}
                      className="rounded-md border border-[var(--border)] bg-[var(--canvas)] px-2 py-1 text-xs text-[var(--muted)] hover:border-[var(--accent)] hover:text-[var(--ink)] cursor-pointer"
                    >
                      + {f.label ?? f.key}
                    </button>
                  ))}
                </div>
              ) : (
                <p className="mt-2 text-xs text-[var(--ok-ink)]">All external integrations are ready.</p>
              )}
            </Panel>
          ) : null}

          {/* Upcoming Meetings */}
          <Panel
            title="Upcoming meetings"
            actions={
              <Button size="sm" variant="ghost" onClick={() => navigate('/work/meetings')}>
                All
              </Button>
            }
            noPadding
          >
            {upcomingMeetings.length === 0 ? (
              <div className="flex items-center gap-2.5 px-4 py-5 text-xs text-[var(--muted)]">
                <Calendar className="h-4 w-4 text-[var(--subtle)]" />
                <span>No upcoming meetings scheduled.</span>
              </div>
            ) : (
              <div className="divide-y divide-[var(--border)]">
                {upcomingMeetings.map((m: any) => (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => navigate('/work/meetings')}
                    className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left hover:bg-[var(--surface-hover)] cursor-pointer"
                  >
                    <span className="truncate text-xs font-medium text-[var(--ink)]">{m.title}</span>
                    <span className="shrink-0 text-[11px] tabular-nums text-[var(--subtle)]">
                      {formatDateTime(m.starts_at)}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </Panel>
        </div>
      </div>

      {/* Live Domain Pulse — Real /api/overview tiles grouped cleanly */}
      {overviewQ.isLoading ? (
        <TableSkeleton rows={4} cols={3} />
      ) : overviewQ.error ? (
        <ErrorBanner message={overviewQ.error.message} onRetry={() => void overviewQ.refetch()} />
      ) : orderedGroups.length > 0 ? (
        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          {orderedGroups.map((group) => {
            const items = tiles.filter((t) => t.group === group);
            return (
              <Panel key={group} title={group} noPadding>
                <div className="divide-y divide-[var(--border)]">
                  {items.map((tile) => {
                    const isZero = tile.value === 0 || tile.value === '0';
                    return (
                      <button
                        key={`${group}-${tile.label}`}
                        type="button"
                        onClick={() => navigate(resolveBackendLink(tile.link))}
                        className="group flex w-full items-center justify-between gap-4 px-4 py-3 text-left transition-colors hover:bg-[var(--surface-hover)] cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="truncate text-sm font-medium text-[var(--ink)]">{tile.label}</div>
                          {tile.sub ? <div className="truncate text-xs text-[var(--subtle)]">{tile.sub}</div> : null}
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span
                            className={cn(
                              'text-sm font-semibold tabular-nums',
                              tile.alert
                                ? 'text-[var(--bad-ink)]'
                                : isZero
                                  ? 'text-[var(--subtle)]'
                                  : 'text-[var(--ink)]',
                            )}
                          >
                            {String(tile.value)}
                          </span>
                          <ArrowRight className="h-3.5 w-3.5 text-[var(--subtle)] opacity-0 transition-opacity group-hover:opacity-100" />
                        </div>
                      </button>
                    );
                  })}
                </div>
              </Panel>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
