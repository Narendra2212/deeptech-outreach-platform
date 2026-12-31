import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FileSpreadsheet,
  FlaskConical,
  Globe,
  Mail,
  MessageSquareReply,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Send,
  Settings2,
  ShieldBan,
  Sparkles,
  Trash2,
  Upload,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel, StatStrip } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { CampaignAnalyticsCharts } from '@/features/growth/campaigns/CampaignAnalyticsCharts';
import { SentHistoryTab } from '@/features/growth/campaigns/SentHistoryTab';
import { UrlScraperTab } from '@/features/growth/campaigns/UrlScraperTab';
import { api, formatDateTime } from '@/lib/api';
import { cn } from '@/lib/cn';
import { useJelly } from '@/lib/jelly';

interface CampaignItem {
  id: number;
  name: string;
  audience: 'customers' | 'investors';
  state: string;
  sender_name: string;
  daily_limit: number;
  created_by: string;
  approved_by?: string | null;
  steps?: { position: number; wait_days: number; subject?: string | null; body: string }[];
  updated_at?: string | null;
  created_at?: string | null;
}

interface EmailRow {
  recipient_id: number;
  message_id?: number | null;
  full_name: string;
  email: string;
  organization: string;
  role?: string | null;
  step: number;
  subject: string;
  body_preview: string;
  body_text?: string;
  note?: string | null;
  status: 'queued' | 'sent' | 'failed' | 'ambiguous' | 'reverted' | 'suppressed';
  sent_at?: string | null;
  provider?: string | null;
  provider_message_id?: string | null;
  thread_id?: string | null;
  reverted: boolean;
  reply_class?: string | null;
  replied_at?: string | null;
  reply_snippet?: string | null;
  error_detail?: string | null;
}

interface CampaignReadinessPayload {
  mail_ready: boolean;
  mail_provider?: string | null;
  sender?: string | null;
  supports_reply_sync: boolean;
  opt_out_link: boolean;
  v2_dispatch_enabled: boolean;
  cooldown_days: number;
}

interface SendingModeRow {
  area: string;
  mode: 'draft_only' | 'approval' | 'controlled';
  new_people_a_day: number;
  reason: string;
  changed_by: string;
}

interface AnalyticsPayload {
  campaign_id: number;
  campaign_name: string;
  state: string;
  summary: {
    total_recipients: number;
    sent: number;
    queued: number;
    failed: number;
    ambiguous?: number;
    suppressed: number;
    reverted: number;
    reply_rate_pct: number;
    interested: number;
    bounced: number;
    unsubscribed: number;
  };
  daily_series: { date: string; sent: number; reverted: number; failed: number }[];
  funnel: { stage: string; count: number }[];
  reply_breakdown: { name: string; count: number }[];
  emails: EmailRow[];
}

export function CampaignsPage() {
  const qc = useQueryClient();
  const jelly = useJelly();
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [tab, setTab] = useState<'workspace' | 'url_scraper' | 'sent_history' | 'sending_mode' | 'do_not_contact'>('workspace');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [statusFilter, setStatusFilter] = useState<'all' | 'reverted' | 'sent' | 'queued' | 'failed' | 'ambiguous'>('all');
  const [createOpen, setCreateOpen] = useState(false);
  const [scrapeOpen, setScrapeOpen] = useState(false);
  const [suppressOpen, setSuppressOpen] = useState(false);
  const [editModeRow, setEditModeRow] = useState<SendingModeRow | null>(null);
  const [revertTarget, setRevertTarget] = useState<{ recipient_id: number; full_name: string } | null>(null);
  const [inspectRow, setInspectRow] = useState<EmailRow | null>(null);
  const [editSubject, setEditSubject] = useState('');
  const [editBody, setEditBody] = useState('');
  const [rewritePrompt, setRewritePrompt] = useState('');
  const [lastBanner, setLastBanner] = useState<string | null>(null);
  const [needsDraftApproval, setNeedsDraftApproval] = useState(false);
  const [activeJob, setActiveJob] = useState<{ campaignId: number; jobId: number } | null>(null);

  const readinessQ = useQuery({
    queryKey: ['campaigns-v2-readiness'],
    queryFn: () => api.get<CampaignReadinessPayload>('/api/v2/campaigns/ready'),
  });

  const listQ = useQuery({
    queryKey: ['campaigns-v2'],
    queryFn: () => api.get<{ items: CampaignItem[]; total: number }>('/api/v2/campaigns'),
  });

  const campaigns = listQ.data?.items ?? [];
  const activeCampaignId = selectedId ?? campaigns[0]?.id ?? null;
  const activeCampaign = campaigns.find((c) => c.id === activeCampaignId) ?? null;

  const analyticsQ = useQuery({
    queryKey: ['campaign-v2-analytics', activeCampaignId],
    queryFn: () => api.get<AnalyticsPayload>(`/api/v2/campaigns/${activeCampaignId}/analytics`),
    enabled: activeCampaignId !== null && tab === 'workspace',
  });

  useEffect(() => {
    if (!activeCampaign) {
      jelly.setPageContext({ page: 'campaigns', title: 'Email Campaigns' });
      return;
    }
    jelly.setPageContext({
      page: 'campaigns',
      title: 'Email Campaigns',
      campaignId: activeCampaign.id,
      campaignName: activeCampaign.name,
      campaignState: activeCampaign.state,
      summary: analyticsQ.data?.summary ?? undefined,
    });
    return () => jelly.setPageContext(null);
  }, [activeCampaign, analyticsQ.data?.summary, jelly.setPageContext]);

  const modesQ = useQuery({
    queryKey: ['sending-modes-v2'],
    queryFn: () => api.get<SendingModeRow[]>('/api/v2/sending-modes'),
    enabled: tab === 'sending_mode',
  });

  const dispatchJobQ = useQuery({
    queryKey: ['campaign-v2-dispatch-job', activeJob?.campaignId, activeJob?.jobId],
    queryFn: () =>
      api.get<any>(`/api/v2/campaigns/${activeJob!.campaignId}/dispatches/${activeJob!.jobId}`),
    enabled: activeJob !== null,
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return !st || st === 'queued' || st === 'running' ? 1500 : false;
    },
  });

  useEffect(() => {
    const res = dispatchJobQ.data;
    if (!activeJob || !res) return;
    if (res.status === 'queued' || res.status === 'running') return;
    if (res.status === 'ambiguous' || (res.ambiguous ?? 0) > 0) {
      jelly.setExpression(
        'alert',
        `${res.ambiguous} email(s) had an unclear send outcome — review before retrying.`,
      );
      toast.warning(
        `Sent: ${res.sent}, Ambiguous (do not retry): ${res.ambiguous}, Failed: ${res.failed}`,
      );
    } else if (res.status === 'failed') {
      jelly.setExpression('alert', res.error_detail ?? 'Dispatch job failed');
      toast.error(res.error_detail ?? 'Dispatch job failed');
    } else {
      jelly.setExpression(
        res.failed > 0 ? 'alert' : 'proud',
        `${res.dry_run ? 'Simulated' : 'Sent'} ${res.sent} email(s)${res.failed ? `, ${res.failed} failed` : ''}.`,
      );
      toast.success(
        `${res.dry_run ? 'Dry-run sent' : 'Emails sent'}: ${res.sent}, Failed: ${res.failed}`,
      );
    }
    setActiveJob(null);
    void qc.invalidateQueries({ queryKey: ['campaigns-v2'] });
    void qc.invalidateQueries({ queryKey: ['campaign-v2-analytics', activeJob.campaignId] });
  }, [dispatchJobQ.data, activeJob, jelly, qc]);

  const suppQ = useQuery({
    queryKey: ['suppressions-v2'],
    queryFn: () => api.get<any[]>('/api/v2/suppressions', { limit: 500 }),
    enabled: tab === 'do_not_contact',
  });

  const refreshAll = (idOverride?: number) => {
    void qc.invalidateQueries({ queryKey: ['campaigns-v2'] });
    const targetId = idOverride ?? activeCampaignId;
    if (targetId) {
      void qc.invalidateQueries({ queryKey: ['campaign-v2-analytics', targetId] });
    }
  };

  /** Ensure a campaign exists when uploading Excel or scraping straight from a blank state. */
  const ensureCampaign = async (defaultName: string, audience: 'customers' | 'investors' = 'investors'): Promise<number> => {
    if (activeCampaignId) return activeCampaignId;
    const created = await api.post<CampaignItem>('/api/v2/campaigns', {
      name: defaultName,
      audience,
      sender_name: 'Aerora Team',
      daily_limit: 20,
      steps: [
        {
          position: 1,
          wait_days: 0,
          subject: 'Introduction — Aerora Dynamics & {{company}}',
          body: 'Hi {{name}},\n\n{{note}}\n\nWould love to connect briefly.\n\nBest,\n{{sender}}',
        },
      ],
    });
    setSelectedId(created.id);
    return created.id;
  };

  const uploadExcel = useMutation({
    mutationFn: async (file: File) => {
      const baseName = file.name.replace(/\.[^.]+$/, '') || 'Excel Outreach';
      const cid = await ensureCampaign(baseName, 'customers');
      const fd = new FormData();
      fd.append('file', file);
      jelly.setExpression('thinking', `Reading ${file.name}…`);
      const res = await api.upload<any>(`/api/v2/campaigns/${cid}/imports`, fd);
      return { cid, res };
    },
    onSuccess: ({ cid, res }) => {
      const msg = `Excel loaded (${res.filename}): +${res.imported} recipients saved (${res.blocked_suppressed} DNC blocked, ${res.skipped_duplicate} dupes, ${res.invalid_count} invalid). Click "AI Personalize All" or approve drafts before sending.`;
      setLastBanner(msg);
      if (res.imported > 0) setNeedsDraftApproval(true);
      jelly.setExpression('excited', `Imported ${res.imported} rows! Ready for AI personalization.`);
      toast.success(`Imported ${res.imported} rows from ${res.filename}`);
      refreshAll(cid);
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const enrichDomains = useMutation({
    mutationFn: async () => {
      if (!activeCampaignId) throw new Error('Select a campaign first');
      jelly.setExpression('thinking', 'Scraping each recipient website for thesis & company facts…');
      return api.post<any>(`/api/v2/campaigns/${activeCampaignId}/enrich-domains`, {});
    },
    onSuccess: (res) => {
      jelly.setExpression(
        res.recipients_enriched > 0 ? 'proud' : 'happy',
        `Enriched ${res.recipients_enriched} recipient(s) from ${res.domains_scanned} website(s).`,
      );
      toast.success(
        `Enriched ${res.recipients_enriched} contact(s) from ${res.domains_scanned} domain(s) — now click AI Personalize All`,
      );
      refreshAll();
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const aiPersonalize = useMutation({
    mutationFn: async () => {
      if (!activeCampaignId) throw new Error('Create or select a campaign first.');
      const char = activeCampaign?.audience === 'investors' ? 'atlas' : 'scout';
      jelly.setExpression('working', 'AI Agent is reading your sheet & drafting personalized emails…');
      return api.post<any>(`/api/v2/campaigns/${activeCampaignId}/ai-personalize`, {
        character: char,
        max_recipients: 25,
      });
    },
    onSuccess: (res) => {
      setLastBanner(
        `AI (${res.model}) personalized ${res.personalized} email(s)${res.flagged ? ` · ${res.flagged} flagged by guardrails` : ''}. Review rows below, then approve drafts before dispatching.`,
      );
      if (res.personalized > 0) setNeedsDraftApproval(true);
      jelly.setExpression(res.flagged ? 'alert' : 'proud', res.jelly?.message ?? `Personalized ${res.personalized} emails!`);
      toast.success(`Personalized ${res.personalized} email(s) via decoupled agent-service`);
      refreshAll();
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const dispatchMail = useMutation({
    mutationFn: async ({ dryRun }: { dryRun: boolean }) => {
      if (!activeCampaignId) throw new Error('Select a campaign first');
      jelly.setExpression('working', dryRun ? 'Queueing dry-run dispatch…' : 'Queueing email dispatch…');
      const idempotencyKey =
        typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID()
          : `dispatch-${activeCampaignId}-${Date.now()}`;
      return api.post<any>(
        `/api/v2/campaigns/${activeCampaignId}/dispatch`,
        {
          limit: activeCampaign?.daily_limit ?? 20,
          dry_run: dryRun,
        },
        undefined,
        { idempotencyKey },
      );
    },
    onSuccess: (res) => {
      if (res?.job_id && (res.status === 'queued' || res.status === 'running') && activeCampaignId) {
        setActiveJob({ campaignId: activeCampaignId, jobId: res.job_id });
        jelly.setExpression('working', `Dispatch job #${res.job_id} queued in worker…`);
        toast.info(`Dispatch job #${res.job_id} queued — tracking progress live.`);
        refreshAll();
        return;
      }
      if (res.status === 'ambiguous' || (res.ambiguous ?? 0) > 0) {
        jelly.setExpression('alert', `${res.ambiguous} email(s) had an unclear send outcome — review before retrying.`);
        toast.warning(`Sent: ${res.sent}, Ambiguous (do not retry): ${res.ambiguous}, Failed: ${res.failed}`);
        refreshAll();
        return;
      }
      jelly.setExpression(
        res.failed > 0 ? 'alert' : 'proud',
        `${res.dry_run ? 'Simulated' : 'Sent'} ${res.sent} email(s)${res.failed ? `, ${res.failed} failed` : ''}.`,
      );
      toast.success(`${res.dry_run ? 'Dry-run sent' : 'Emails sent'}: ${res.sent}, Failed: ${res.failed}`);
      refreshAll();
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const syncReplies = useMutation({
    mutationFn: async () => {
      if (!activeCampaignId) throw new Error('Select a campaign first');
      jelly.setExpression('thinking', 'Checking email threads for reverts…');
      return api.post<any>(`/api/v2/campaigns/${activeCampaignId}/sync-replies?days=30`, {});
    },
    onSuccess: (res) => {
      if (res.supported === false) {
        jelly.setExpression('happy', res.reason ?? 'Automatic reply sync is not supported on this channel.');
        toast.info(res.reason ?? 'Automatic reply sync is not supported for SMTP — use Gmail OAuth or log replies manually.');
        return;
      }
      jelly.setExpression(
        res.new_reverts > 0 ? 'excited' : 'happy',
        `Checked ${res.threads_checked} threads — ${res.new_reverts} new revert(s).`,
      );
      toast.success(`Checked ${res.threads_checked} email threads · ${res.new_reverts} reverts found`);
      refreshAll();
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const lifecycleOp = useMutation({
    mutationFn: ({ op, body }: { op: string; body?: unknown }) =>
      api.post(`/api/v2/campaigns/${activeCampaignId}/${op}`, body ?? {}),
    onSuccess: (_, v) => {
      if (v.op === 'approve-and-start' || v.op === 'approve-messages') {
        setNeedsDraftApproval(false);
      }
      toast.success(`Campaign ${v.op.replace(/-/g, ' ')}`);
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const sendTestMail = useMutation({
    mutationFn: (recipientId: number) =>
      api.post<{ campaign_id: number; sent_to: string; provider: string }>(
        `/api/v2/campaigns/${activeCampaignId}/test`,
        { recipient_id: recipientId },
      ),
    onSuccess: (res) => {
      toast.success(`Test email sent to ${res.sent_to} via ${res.provider}`);
      jelly.setExpression('happy', `Sent test preview to ${res.sent_to}`);
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const deleteRecipient = useMutation({
    mutationFn: (recipientId: number) =>
      api.del<{ campaign_id: number; recipient_id: number; deleted: boolean }>(
        `/api/v2/campaigns/${activeCampaignId}/recipients/${recipientId}`,
      ),
    onSuccess: () => {
      toast.success('Recipient removed from campaign');
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const clearUnsent = useMutation({
    mutationFn: () =>
      api.del<{ campaign_id: number; deleted: number; kept_sent: number }>(
        `/api/v2/campaigns/${activeCampaignId}/recipients`,
      ),
    onSuccess: (res) => {
      const keptMsg = res.kept_sent > 0 ? ` (${res.kept_sent} already-sent row(s) kept for audit)` : '';
      toast.success(`Removed ${res.deleted} unsent recipient(s)${keptMsg}`);
      setLastBanner(`Cleared ${res.deleted} unsent recipient(s)${keptMsg}. Upload a fresh Excel/CSV anytime.`);
      refreshAll();
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const analytics = analyticsQ.data;
  const readiness = readinessQ.data;
  const emails = analytics?.emails ?? [];
  const filteredEmails =
    statusFilter === 'all'
      ? emails
      : statusFilter === 'reverted'
        ? emails.filter((e) => e.reverted)
        : emails.filter((e) => e.status === statusFilter);

  const openInspector = (row: EmailRow) => {
    setInspectRow(row);
    setEditSubject(row.subject);
    setEditBody(row.body_text || row.body_preview || '');
    setRewritePrompt('');
  };

  const inspectIndex = inspectRow
    ? filteredEmails.findIndex((r) => r.recipient_id === inspectRow.recipient_id)
    : -1;

  const stepInspector = (delta: -1 | 1) => {
    if (inspectIndex < 0) return;
    const next = filteredEmails[inspectIndex + delta];
    if (next) openInspector(next);
  };

  const saveInspectedEmail = async (advanceAfter: boolean) => {
    if (!activeCampaignId || !inspectRow) return;
    await api.patch(`/api/v2/campaigns/${activeCampaignId}/emails/${inspectRow.recipient_id}`, {
      subject: editSubject,
      body_text: editBody,
    });
    if (activeCampaign?.state === 'active') {
      setNeedsDraftApproval(true);
    }
    toast.success('Personalized email saved');
    refreshAll();
    if (advanceAfter && inspectIndex >= 0 && inspectIndex + 1 < filteredEmails.length) {
      openInspector(filteredEmails[inspectIndex + 1]);
    } else {
      setInspectRow(null);
    }
  };

  useEffect(() => {
    if (!inspectRow) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.key === 'ArrowLeft') {
        e.preventDefault();
        stepInspector(-1);
      } else if (e.altKey && e.key === 'ArrowRight') {
        e.preventDefault();
        stepInspector(1);
      } else if (e.altKey && e.key === 'Enter') {
        e.preventDefault();
        void saveInspectedEmail(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  return (
    <div>
      {/* Hidden global file input — always mounted so "+ Upload Excel / CSV" works immediately even with 0 campaigns */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".xlsx,.xlsm,.csv,.tsv"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) uploadExcel.mutate(f);
          e.target.value = '';
        }}
      />

      <PageHeader
        title="Email Campaigns & AI Outreach"
        description="Two ways to start: upload your Excel/CSV sheet OR let the AI agent scrape VCs & prospects from the web, personalize every email, then review and send via SMTP (GoDaddy) or Gmail."
        actions={
          tab === 'do_not_contact' ? (
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setSuppressOpen(true)}>
              Add suppression
            </Button>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                loading={uploadExcel.isPending}
                icon={<Upload className="h-3.5 w-3.5" />}
                onClick={() => fileInputRef.current?.click()}
              >
                + Excel / CSV
              </Button>
              <Button
                variant="primary"
                size="sm"
                icon={<Globe className="h-3.5 w-3.5" />}
                onClick={() => setScrapeOpen(true)}
              >
                Scrape VCs &amp; Leads
              </Button>
              <Button variant="secondary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
                New campaign
              </Button>
            </div>
          )
        }
        tabs={[
          { id: 'workspace', label: 'Campaigns & Analytics', count: campaigns.length },
          { id: 'url_scraper', label: 'URL Scraper' },
          { id: 'sent_history', label: 'Sent History & Cooldown' },
          { id: 'sending_mode', label: 'Sending modes' },
          { id: 'do_not_contact', label: 'Do not contact' },
        ]}
        activeTab={tab}
        onTabChange={(id) => setTab(id as typeof tab)}
      />

      {tab === 'workspace' ? (
        <div className="space-y-6">
          {/* Live Mail Channel Readiness Pill (prefetched from /api/v2/campaigns/ready) */}
          {readiness ? (
            <div
              className={cn(
                'flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2 text-xs',
                readiness.mail_ready
                  ? 'border-emerald-500/25 bg-emerald-500/5 text-[var(--ink)]'
                  : 'border-amber-500/35 bg-amber-500/10 text-[var(--ink)]',
              )}
            >
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={cn(
                    'h-2 w-2 rounded-full',
                    readiness.mail_ready ? 'bg-emerald-500' : 'bg-amber-500',
                  )}
                />
                {readiness.mail_ready ? (
                  <>
                    <span className="font-semibold">
                      Outbound mail ready ({(readiness.mail_provider ?? 'mail').toUpperCase()})
                    </span>
                    <span className="font-mono text-[11px] text-[var(--muted)]">{readiness.sender}</span>
                    <span className="rounded-full bg-[var(--surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--muted)] tabular-nums">
                      {readiness.cooldown_days}d cooldown guard
                    </span>
                    {!readiness.supports_reply_sync ? (
                      <span className="rounded-full bg-[var(--surface)] px-2 py-0.5 text-[10px] text-[var(--muted)]">
                        Manual revert logging (SMTP)
                      </span>
                    ) : null}
                  </>
                ) : (
                  <span className="flex items-center gap-1.5 font-medium">
                    <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
                    Outbound email is not configured yet — Dry-Run works, live sending requires SMTP or Gmail setup.
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {activeJob ? (
                  <span className="rounded-full bg-[var(--accent)]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[var(--accent)] tabular-nums">
                    Dispatch job #{activeJob.jobId} running…
                  </span>
                ) : null}
                {!readiness.mail_ready ? (
                  <Link
                    to="/system/settings"
                    className="font-semibold text-[var(--accent)] underline-offset-2 hover:underline"
                  >
                    Configure in Settings →
                  </Link>
                ) : null}
              </div>
            </div>
          ) : null}

          {/* Dual-Path Onboarding / Quick Start Cards — always obvious when empty */}
          {campaigns.length === 0 && !listQ.isLoading ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <Panel
                title="Path 1 — Bring Your Own Excel / CSV Sheet"
                description="Already have contacts, VCs, or leads in a sheet? Drop it in, save every row to the database, and let the AI agent read your columns to personalize each email."
              >
                <div className="space-y-3">
                  <p className="text-xs text-[var(--muted)]">
                    Columns detected automatically: <code className="font-mono">Email</code>,{' '}
                    <code className="font-mono">Full Name</code>, <code className="font-mono">Company</code>,{' '}
                    <code className="font-mono">Role</code>, <code className="font-mono">Note</code> + any extra columns.
                  </p>
                  <Button
                    variant="primary"
                    loading={uploadExcel.isPending}
                    icon={<FileSpreadsheet className="h-4 w-4" />}
                    onClick={() => fileInputRef.current?.click()}
                  >
                    Upload Excel (.xlsx) or CSV
                  </Button>
                </div>
              </Panel>

              <Panel
                title="Path 2 — Scrape VCs, Fundraisers & Leads from the Web"
                description="No sheet yet? Tell the decoupled AI agent who to target (or paste VC/company URLs). It scrapes their live sites, fills the sheet with published emails & thesis facts, and drafts personalized messages."
              >
                <div className="space-y-3">
                  <p className="text-xs text-[var(--muted)]">
                    Runs inside <code className="font-mono">apps/agent_service</code> with SSRF protection, DNC filtering, and human-in-the-loop review before anything touches Gmail.
                  </p>
                  <Button
                    variant="primary"
                    icon={<Globe className="h-4 w-4" />}
                    onClick={() => setScrapeOpen(true)}
                  >
                    Scrape &amp; Auto-Fill Campaign
                  </Button>
                </div>
              </Panel>
            </div>
          ) : null}

          {/* Campaign Selector Strip */}
          {campaigns.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              {campaigns.map((c) => {
                const active = c.id === activeCampaignId;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => {
                      setSelectedId(c.id);
                      setLastBanner(null);
                      setNeedsDraftApproval(false);
                    }}
                    className={cn(
                      'flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-[transform,background-color] duration-150 active:scale-[0.97] cursor-pointer',
                      active
                        ? 'border-[var(--accent)] bg-[var(--accent)] text-white shadow-[var(--shadow-sm)]'
                        : 'border-[var(--border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)]',
                    )}
                  >
                    <Mail className="h-3.5 w-3.5" />
                    <span>{c.name}</span>
                    <span
                      className={cn(
                        'rounded-full px-1.5 py-0.5 text-[10px] capitalize',
                        active ? 'bg-white/20 text-white' : 'bg-[var(--surface-subtle)] text-[var(--muted)]',
                      )}
                    >
                      {c.audience} · {c.state.replace('_', ' ')}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : null}

          {activeCampaign ? (
            <>
              {/* 3-Stage Guided Pipeline: 1. Source -> 2. Personalize & Approve -> 3. Dispatch & Track */}
              <Panel
                title={activeCampaign.name}
                description={`Audience: ${activeCampaign.audience} · Sender: ${activeCampaign.sender_name} · Daily cap: ${activeCampaign.daily_limit}/day`}
                actions={
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge
                      status={activeCampaign.state.replace('_', ' ')}
                      tone={
                        activeCampaign.state === 'active'
                          ? 'ok'
                          : activeCampaign.state === 'paused'
                            ? 'warn'
                            : 'neutral'
                      }
                    />
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={<Sparkles className="h-3.5 w-3.5 text-[var(--accent)]" />}
                      onClick={() =>
                        jelly.openDrawer(
                          `Inspect campaign #${activeCampaign.id} ("${activeCampaign.name}") and tell me what is blocking sends or needs attention.`,
                        )
                      }
                    >
                      Ask Jelly
                    </Button>
                  </div>
                }
              >
                <div className="space-y-3">
                  <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-3">
                    {/* Stage 1: Contacts Source */}
                    <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)]/60 p-2.5 space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                        <span>1. Load Contacts</span>
                        <span className="tabular-nums">{analytics?.summary.total_recipients ?? 0} total</span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={uploadExcel.isPending}
                          icon={<Upload className="h-3.5 w-3.5" />}
                          onClick={() => fileInputRef.current?.click()}
                        >
                          + Excel / CSV
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          icon={<Globe className="h-3.5 w-3.5" />}
                          onClick={() => setScrapeOpen(true)}
                        >
                          Scrape Web
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={enrichDomains.isPending}
                          icon={<Globe className="h-3.5 w-3.5" />}
                          title="Crawl each recipient's email domain website to enrich notes before AI personalisation"
                          onClick={() => enrichDomains.mutate()}
                        >
                          Enrich Domains
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={clearUnsent.isPending}
                          disabled={(analytics?.summary.queued ?? 0) + (analytics?.summary.failed ?? 0) === 0}
                          title="Delete all unsent Excel/imported recipients (already-sent emails are always preserved)"
                          icon={<Trash2 className="h-3.5 w-3.5" />}
                          onClick={() => {
                            const count = (analytics?.summary.queued ?? 0) + (analytics?.summary.failed ?? 0);
                            if (
                              window.confirm(
                                `Remove ${count} unsent recipient(s) from "${activeCampaign.name}"? Already-sent emails will be preserved.`,
                              )
                            ) {
                              clearUnsent.mutate();
                            }
                          }}
                        >
                          Clear Unsent
                        </Button>
                      </div>
                    </div>

                    {/* Stage 2: Personalize & Approve Drafts */}
                    <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)]/60 p-2.5 space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                        <span>2. Personalize &amp; Approve</span>
                        <span className="tabular-nums">{analytics?.summary.queued ?? 0} queued</span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          size="sm"
                          variant="primary"
                          loading={aiPersonalize.isPending}
                          disabled={(analytics?.summary.queued ?? 0) === 0}
                          icon={<Sparkles className="h-3.5 w-3.5" />}
                          onClick={() => aiPersonalize.mutate()}
                        >
                          AI Personalize All
                        </Button>
                        {activeCampaign.state === 'draft' || activeCampaign.state === 'pending_approval' ? (
                          <Button
                            size="sm"
                            variant="secondary"
                            loading={lifecycleOp.isPending}
                            icon={<CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />}
                            onClick={() => lifecycleOp.mutate({ op: 'approve-and-start' })}
                          >
                            Approve &amp; Start
                          </Button>
                        ) : activeCampaign.state === 'paused' ? (
                          <Button
                            size="sm"
                            variant="secondary"
                            loading={lifecycleOp.isPending}
                            icon={<RotateCcw className="h-3.5 w-3.5 text-emerald-500" />}
                            onClick={() => lifecycleOp.mutate({ op: 'resume' })}
                          >
                            Resume Campaign
                          </Button>
                        ) : activeCampaign.state === 'active' ? (
                          <Button
                            size="sm"
                            variant={needsDraftApproval ? 'primary' : 'secondary'}
                            loading={lifecycleOp.isPending}
                            icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                            title="Bind content-hash approval to newly imported, personalized, or edited drafts"
                            onClick={() => lifecycleOp.mutate({ op: 'approve-messages' })}
                          >
                            {needsDraftApproval ? 'Approve Updated Drafts' : 'Approve Drafts'}
                          </Button>
                        ) : null}
                      </div>
                    </div>

                    {/* Stage 3: Dispatch & Track Reverts */}
                    <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)]/60 p-2.5 space-y-2">
                      <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                        <span>3. Dispatch &amp; Track</span>
                        <span className="tabular-nums">{analytics?.summary.sent ?? 0} sent</span>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={dispatchMail.isPending}
                          icon={<Play className="h-3.5 w-3.5" />}
                          onClick={() => dispatchMail.mutate({ dryRun: true })}
                        >
                          Dry-Run
                        </Button>
                        <Button
                          size="sm"
                          variant="primary"
                          loading={dispatchMail.isPending}
                          disabled={activeCampaign.state !== 'active' || readiness?.mail_ready === false}
                          title={
                            readiness?.mail_ready === false
                              ? 'Configure SMTP or Gmail credentials in Settings first'
                              : activeCampaign.state !== 'active'
                                ? 'Approve & Start this campaign before live sending'
                                : 'Queue live email dispatch via worker'
                          }
                          icon={<Send className="h-3.5 w-3.5" />}
                          onClick={() => dispatchMail.mutate({ dryRun: false })}
                        >
                          Send Email
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          loading={syncReplies.isPending}
                          icon={<RefreshCw className="h-3.5 w-3.5" />}
                          onClick={() => syncReplies.mutate()}
                        >
                          Sync Reverts
                        </Button>
                        {activeCampaign.state === 'active' ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            loading={lifecycleOp.isPending}
                            icon={<Pause className="h-3.5 w-3.5" />}
                            onClick={() =>
                              lifecycleOp.mutate({ op: 'pause', body: { reason: 'Paused by operator' } })
                            }
                          >
                            Pause
                          </Button>
                        ) : null}
                      </div>
                    </div>
                  </div>

                  {needsDraftApproval && activeCampaign.state === 'active' ? (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-1.5 text-xs">
                      <span className="font-medium text-amber-700 dark:text-amber-300">
                        New or edited drafts need content-hash approval before Send Email will dispatch them.
                      </span>
                      <Button
                        size="sm"
                        variant="secondary"
                        loading={lifecycleOp.isPending}
                        icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                        onClick={() => lifecycleOp.mutate({ op: 'approve-messages' })}
                      >
                        Approve Drafts Now
                      </Button>
                    </div>
                  ) : null}

                  {lastBanner ? (
                    <div className="text-xs font-semibold text-[var(--ok-ink)]">{lastBanner}</div>
                  ) : null}
                </div>
              </Panel>

              {/* Live KPI Strip */}
              <StatStrip
                items={[
                  { label: 'Sheet Recipients', value: analytics?.summary.total_recipients ?? 0 },
                  { label: 'Emails Sent', value: analytics?.summary.sent ?? 0, tone: 'ok' },
                  {
                    label: 'Reverts (Replies)',
                    value: analytics?.summary.reverted ?? 0,
                    hint: `${analytics?.summary.reply_rate_pct ?? 0}% reply rate`,
                    tone: (analytics?.summary.reverted ?? 0) > 0 ? 'ok' : 'neutral',
                  },
                  {
                    label: 'Interested / Queued',
                    value: `${analytics?.summary.interested ?? 0} / ${analytics?.summary.queued ?? 0}`,
                    hint: `${analytics?.summary.failed ?? 0} failed · ${analytics?.summary.ambiguous ?? 0} ambiguous · ${analytics?.summary.bounced ?? 0} bounced`,
                    tone: (analytics?.summary.ambiguous ?? 0) > 0 ? 'warn' : 'neutral',
                  },
                ]}
              />

              {/* Recharts Analytics Row */}
              <CampaignAnalyticsCharts
                dailySeries={analytics?.daily_series ?? []}
                funnel={analytics?.funnel ?? []}
                replyBreakdown={analytics?.reply_breakdown ?? []}
              />

              {/* Per-Email Delivery & Revert Ledger */}
              <Panel
                title="Per-Email Sheet, AI Drafts & Revert Tracking"
                description="Click any row to read/edit the personalized email or ask the AI agent to rewrite it before sending"
                actions={
                  <div className="flex flex-wrap gap-1.5">
                    {(['all', 'reverted', 'sent', 'queued', 'failed', 'ambiguous'] as const).map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setStatusFilter(f)}
                        className={cn(
                          'rounded-lg px-2.5 py-1 text-xs font-semibold capitalize cursor-pointer',
                          statusFilter === f
                            ? 'bg-[var(--accent)] text-white'
                            : 'bg-[var(--surface-subtle)] text-[var(--muted)] hover:text-[var(--ink)]',
                        )}
                      >
                        {f}
                      </button>
                    ))}
                  </div>
                }
              >
                <DataTable
                  rows={filteredEmails}
                  loading={analyticsQ.isLoading}
                  rowKey={(r, i) => `${r.recipient_id}-${r.step}-${i}`}
                  onRowClick={openInspector}
                  emptyTitle="No recipients in this campaign yet"
                  emptyDescription="Click '+ Excel / CSV' to upload your sheet or 'Scrape Web' to discover VCs and prospects automatically."
                  columns={[
                    {
                      key: 'full_name',
                      header: 'Recipient',
                      sortable: true,
                      render: (r) => (
                        <div>
                          <div className="font-semibold">{r.full_name}</div>
                          <div className="font-mono text-[11px] text-[var(--muted)]">{r.email}</div>
                        </div>
                      ),
                    },
                    {
                      key: 'organization',
                      header: 'Org / Context',
                      sortable: true,
                      render: (r) => (
                        <div>
                          <div className="font-medium">{r.organization}</div>
                          {r.note ? (
                            <div className="max-w-[200px] truncate text-[11px] text-[var(--subtle)]" title={r.note}>
                              {r.note}
                            </div>
                          ) : null}
                        </div>
                      ),
                    },
                    {
                      key: 'subject',
                      header: 'Personalized Subject',
                      render: (r) => (
                        <div className="max-w-xs truncate" title={r.subject}>
                          {r.subject}
                        </div>
                      ),
                    },
                    {
                      key: 'status',
                      header: 'Status',
                      sortable: true,
                      render: (r) => (
                        <StatusBadge
                          status={
                            r.reverted
                              ? `reverted (${r.reply_class ?? 'reply'})`
                              : r.status === 'ambiguous'
                                ? 'ambiguous (check inbox)'
                                : r.status
                          }
                          tone={
                            r.reverted
                              ? 'ok'
                              : r.status === 'failed'
                                ? 'bad'
                                : r.status === 'ambiguous'
                                  ? 'warn'
                                  : r.status === 'sent'
                                    ? 'info'
                                    : 'neutral'
                          }
                        />
                      ),
                    },
                    {
                      key: 'sent_at',
                      header: 'Sent / Thread',
                      render: (r) => (
                        <div className="text-xs tabular-nums">
                          <div>{r.sent_at ? formatDateTime(r.sent_at) : '—'}</div>
                          {r.thread_id ? (
                            <div className="font-mono text-[10px] text-[var(--subtle)]">{r.thread_id}</div>
                          ) : null}
                        </div>
                      ),
                    },
                    {
                      key: 'revert',
                      header: 'Actions',
                      align: 'right',
                      render: (r) => (
                        <div className="flex items-center justify-end gap-1" onClick={(e) => e.stopPropagation()}>
                          {r.reverted ? (
                            <div className="max-w-[180px] truncate text-xs text-[var(--ok-ink)]" title={r.reply_snippet ?? ''}>
                              {r.reply_snippet || r.reply_class || 'Replied'}
                            </div>
                          ) : (
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={<MessageSquareReply className="h-3.5 w-3.5" />}
                              onClick={() => setRevertTarget({ recipient_id: r.recipient_id, full_name: r.full_name })}
                            >
                              Log revert
                            </Button>
                          )}
                          {(r.status === 'queued' || r.status === 'failed') ? (
                            <Button
                              size="sm"
                              variant="ghost"
                              loading={deleteRecipient.isPending}
                              title={`Remove ${r.email} from this campaign`}
                              icon={<Trash2 className="h-3.5 w-3.5 text-rose-500" />}
                              onClick={() => {
                                if (window.confirm(`Remove ${r.full_name} (${r.email}) from this campaign?`)) {
                                  deleteRecipient.mutate(r.recipient_id);
                                }
                              }}
                            >
                              Delete
                            </Button>
                          ) : null}
                        </div>
                      ),
                    },
                  ]}
                />
              </Panel>
            </>
          ) : null}
        </div>
      ) : null}

      {tab === 'url_scraper' ? (
        <UrlScraperTab
          activeCampaignId={activeCampaignId}
          activeCampaignName={activeCampaign?.name}
          onImported={() => {
            refreshAll();
            setTab('workspace');
          }}
        />
      ) : null}

      {tab === 'sent_history' ? <SentHistoryTab /> : null}

      {tab === 'sending_mode' ? (
        <DataTable
          rows={modesQ.data ?? []}
          loading={modesQ.isLoading}
          rowKey={(r, i) => r.area ?? i}
          searchable={false}
          emptyTitle="No sending policies"
          columns={[
            { key: 'area', header: 'Area', render: (r) => <span className="font-semibold capitalize">{r.area}</span> },
            { key: 'mode', header: 'Mode', render: (r) => <StatusBadge status={r.mode} /> },
            { key: 'new_people_a_day', header: 'Daily cap', align: 'right', render: (r) => <span className="tabular-nums">{r.new_people_a_day}</span> },
            { key: 'reason', header: 'Reason', render: (r) => <span className="text-xs text-[var(--muted)]">{r.reason}</span> },
            { key: 'changed_by', header: 'Updated by', render: (r) => r.changed_by },
            {
              key: 'edit',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="secondary"
                  icon={<Settings2 className="h-3.5 w-3.5" />}
                  onClick={() => setEditModeRow(r)}
                >
                  Edit mode
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {tab === 'do_not_contact' ? (
        <DataTable
          rows={suppQ.data ?? []}
          loading={suppQ.isLoading}
          rowKey={(r, i) => r.id ?? i}
          emptyTitle="No suppressed addresses or domains"
          columns={[
            { key: 'scope', header: 'Scope', render: (r) => <StatusBadge status={r.scope} /> },
            { key: 'value', header: 'Address / Domain', render: (r) => <span className="font-mono text-xs">{r.value}</span> },
            { key: 'reason', header: 'Reason', render: (r) => r.reason },
            {
              key: 'lift',
              header: '',
              align: 'right',
              render: (r) => (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<ShieldBan className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    const reason = window.prompt('Reason to lift suppression:');
                    if (!reason || reason.trim().length < 3) return;
                    await api.post(`/api/v2/suppressions/${r.id}/lift`, { reason: reason.trim() });
                    toast.success('Suppression lifted');
                    void qc.invalidateQueries({ queryKey: ['suppressions-v2'] });
                  }}
                >
                  Lift
                </Button>
              ),
            },
          ]}
        />
      ) : null}

      {/* Slide-Over Email Inspector, Test Preview & Keyboard Draft Review (Alt+Left/Right, Alt+Enter) */}
      <SlideOver
        open={inspectRow !== null}
        onClose={() => setInspectRow(null)}
        title={
          inspectRow
            ? `${inspectRow.full_name} · ${inspectRow.organization}${
                inspectIndex >= 0 ? ` (${inspectIndex + 1} / ${filteredEmails.length})` : ''
              }`
            : 'Email draft'
        }
        description={inspectRow?.email}
        width="xl"
        footer={
          inspectRow ? (
            <div className="flex w-full flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={inspectIndex <= 0}
                  title="Previous draft (Alt+Left)"
                  icon={<ChevronLeft className="h-3.5 w-3.5" />}
                  onClick={() => stepInspector(-1)}
                >
                  Prev
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={inspectIndex < 0 || inspectIndex >= filteredEmails.length - 1}
                  title="Next draft (Alt+Right)"
                  icon={<ChevronRight className="h-3.5 w-3.5" />}
                  onClick={() => stepInspector(1)}
                >
                  Next
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  loading={sendTestMail.isPending}
                  disabled={readiness?.mail_ready === false}
                  title="Send a [TEST] copy of this email to your own configured sender inbox"
                  icon={<FlaskConical className="h-3.5 w-3.5" />}
                  onClick={() => sendTestMail.mutate(inspectRow.recipient_id)}
                >
                  Send Test to Me
                </Button>
              </div>
              <div className="flex items-center gap-2">
                <Button variant="secondary" onClick={() => setInspectRow(null)}>
                  Close
                </Button>
                <Button
                  variant="secondary"
                  icon={<Save className="h-3.5 w-3.5" />}
                  onClick={() => void saveInspectedEmail(false)}
                >
                  Save
                </Button>
                {inspectIndex >= 0 && inspectIndex < filteredEmails.length - 1 ? (
                  <Button
                    variant="primary"
                    title="Save this email and jump to next recipient (Alt+Enter)"
                    icon={<Save className="h-3.5 w-3.5" />}
                    onClick={() => void saveInspectedEmail(true)}
                  >
                    Save &amp; Next
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null
        }
      >
        {inspectRow ? (
          <div className="space-y-4">
            {inspectRow.note ? (
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-subtle)] p-3 text-xs text-[var(--ink)]">
                <div className="font-semibold text-[var(--muted)]">Scraped Thesis / Sheet Context</div>
                <p className="mt-1">{inspectRow.note}</p>
              </div>
            ) : null}

            <div>
              <label className="mb-1 block text-xs font-semibold text-[var(--ink)]">Subject</label>
              <input
                value={editSubject}
                onChange={(e) => setEditSubject(e.target.value)}
                className="h-9 w-full rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-[var(--ink)]">Email body</label>
              <textarea
                rows={10}
                value={editBody}
                onChange={(e) => setEditBody(e.target.value)}
                className="w-full rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] p-3 text-sm leading-relaxed text-[var(--ink)]"
              />
            </div>

            <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 space-y-2">
              <div className="text-xs font-semibold text-[var(--ink)]">Ask AI Agent to rewrite this draft</div>
              <div className="flex gap-2">
                <input
                  value={rewritePrompt}
                  onChange={(e) => setRewritePrompt(e.target.value)}
                  placeholder="e.g., Make it sharper and reference our deep-tech seed round…"
                  className="h-9 flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-xs text-[var(--ink)]"
                />
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!rewritePrompt.trim()}
                  icon={<Wand2 className="h-3.5 w-3.5" />}
                  onClick={async () => {
                    if (!activeCampaignId) return;
                    jelly.setExpression('thinking', 'Rewriting draft…');
                    const res = await api.post<any>(`/api/v2/campaigns/${activeCampaignId}/ai-rewrite`, {
                      character: activeCampaign?.audience === 'investors' ? 'atlas' : 'scout',
                      subject: editSubject,
                      body: editBody,
                      instruction: rewritePrompt.trim(),
                    });
                    setEditBody(res.body);
                    if (res.subject) setEditSubject(res.subject);
                    setRewritePrompt('');
                    jelly.setExpression(res.passed_guardrails ? 'happy' : 'alert', res.jelly?.message);
                    toast.success('Draft rewritten by agent-service');
                  }}
                >
                  Rewrite
                </Button>
              </div>
            </div>
          </div>
        ) : null}
      </SlideOver>

      {/* AI Scrape VCs / Fundraisers / Leads Drawer */}
      <FormDrawer
        open={scrapeOpen}
        onClose={() => setScrapeOpen(false)}
        title="Scrape VCs, Fundraisers & Leads from the Internet"
        description="The decoupled agent-service searches & scrapes live websites, extracts published emails & thesis quotes, fills your campaign sheet, and drafts personalized emails."
        submitLabel="Start Web Scrape & Fill Sheet"
        fields={[
          {
            name: 'query',
            label: 'Who to search & scrape',
            required: true,
            placeholder: 'DeepTech aerospace drone seed venture capital funds',
          },
          {
            name: 'audience',
            label: 'Audience',
            type: 'select',
            defaultValue: activeCampaign?.audience ?? 'investors',
            options: ['investors', 'customers'],
            span: 1,
          },
          { name: 'geography', label: 'Geography', defaultValue: 'India', span: 1 },
          { name: 'max_results', label: 'Max targets (1–25)', type: 'number', defaultValue: 10, span: 1 },
          {
            name: 'character',
            label: 'AI Agent Character',
            type: 'select',
            defaultValue: 'atlas',
            options: [
              { value: 'atlas', label: 'Atlas (Fundraising & VCs)' },
              { value: 'scout', label: 'Scout (B2B Sales)' },
            ],
            span: 1,
          },
          {
            name: 'seed_urls',
            label: 'Optional seed VC / company websites (one per line)',
            type: 'textarea',
            placeholder: 'https://specialeinvest.com\nhttps://pi-ventures.in',
          },
          { name: 'topic', label: 'Outreach topic', placeholder: 'Aerora Dynamics Seed Round — Autonomous Industrial Drones' },
          { name: 'ask', label: 'Call to action', defaultValue: '15-minute intro call next week' },
          { name: 'auto_personalize', label: 'Auto-personalize every scraped contact with AI immediately', type: 'checkbox', defaultValue: true },
        ]}
        onSubmit={async (vals) => {
          const aud = (vals.audience === 'customers' ? 'customers' : 'investors') as 'customers' | 'investors';
          const cid = await ensureCampaign(vals.query.slice(0, 60), aud);
          const seedUrls = String(vals.seed_urls || '')
            .split(/[\n,]+/)
            .map((s) => s.trim())
            .filter(Boolean);
          jelly.setExpression('working', `Scraping web for "${vals.query}"…`);
          const res = await api.post<any>(`/api/v2/campaigns/${cid}/ai-scrape`, {
            query: vals.query,
            geography: vals.geography || 'India',
            max_results: Number(vals.max_results || 10),
            seed_urls: seedUrls,
            character: vals.character || 'atlas',
            auto_personalize: Boolean(vals.auto_personalize),
            topic: vals.topic || undefined,
            ask: vals.ask || undefined,
          });
          setLastBanner(
            `Scraped ${res.sites_scanned} site(s): discovered ${res.discovered}, saved +${res.imported} into sheet, personalized ${res.personalized} email(s).`,
          );
          jelly.setExpression(res.imported > 0 ? 'excited' : 'curious', res.jelly?.message);
          toast.success(`Scraped ${res.sites_scanned} sites · +${res.imported} saved · ${res.personalized} personalized`);
          refreshAll(cid);
        }}
      />

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New campaign"
        description="Define your template with {{name}}, {{company}}, {{role}}, and {{note}} — then upload Excel/CSV or scrape from the web."
        submitLabel="Create campaign"
        fields={[
          { name: 'name', label: 'Campaign name', required: true, placeholder: 'Seed VC Outreach 2026' },
          { name: 'audience', label: 'Audience', type: 'select', defaultValue: 'investors', options: ['investors', 'customers'], span: 1 },
          { name: 'daily_limit', label: 'Daily send limit', type: 'number', defaultValue: 20, span: 1 },
          { name: 'sender_name', label: 'Sender signature name', required: true, placeholder: 'Rudresh' },
          { name: 'subject', label: 'Default subject template', required: true, defaultValue: 'Aerora Dynamics × {{company}}' },
          {
            name: 'body',
            label: 'Default email body template',
            type: 'textarea',
            required: true,
            defaultValue: 'Hi {{name}},\n\n{{note}}\n\nWould love to share our brief technical overview relevant to {{company}}.\n\nBest,\n{{sender}}',
          },
        ]}
        onSubmit={async (vals) => {
          const created = await api.post<CampaignItem>('/api/v2/campaigns', {
            name: vals.name,
            audience: vals.audience || 'investors',
            sender_name: vals.sender_name,
            daily_limit: Number(vals.daily_limit || 20),
            steps: [{ position: 1, wait_days: 0, subject: vals.subject, body: vals.body }],
          });
          setSelectedId(created.id);
          jelly.setExpression('happy', `Campaign "${created.name}" created! Upload Excel or Scrape Web next.`);
          toast.success('Campaign created');
          void qc.invalidateQueries({ queryKey: ['campaigns-v2'] });
        }}
      />

      <FormDrawer
        open={revertTarget !== null}
        onClose={() => setRevertTarget(null)}
        title={`Log revert from ${revertTarget?.full_name ?? 'recipient'}`}
        submitLabel="Save revert"
        fields={[
          { name: 'reply_text', label: 'Reply text / snippet', type: 'textarea', required: true },
          {
            name: 'reply_class',
            label: 'Classification (optional — auto-detected)',
            type: 'select',
            options: ['interested', 'question', 'not_now', 'out_of_office', 'bounce', 'unsubscribe', 'other'],
          },
        ]}
        onSubmit={async (vals) => {
          if (!activeCampaignId || !revertTarget) return;
          await api.post(`/api/v2/campaigns/${activeCampaignId}/replies`, {
            recipient_id: revertTarget.recipient_id,
            reply_text: vals.reply_text,
            ...(vals.reply_class ? { reply_class: vals.reply_class } : {}),
          });
          jelly.setExpression('excited', `Revert logged for ${revertTarget.full_name}!`);
          toast.success('Revert recorded');
          refreshAll();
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
          await api.post('/api/v2/suppressions', vals);
          toast.success('Added to Do Not Contact list');
          void qc.invalidateQueries({ queryKey: ['suppressions-v2'] });
        }}
      />

      <FormDrawer
        open={editModeRow !== null}
        onClose={() => setEditModeRow(null)}
        title={`Update Sending Mode · ${editModeRow?.area ?? ''}`}
        description="Controls whether outbound email campaigns in this area stay in draft_only, require human approval, or allow controlled sending."
        submitLabel="Save sending policy"
        fields={[
          {
            name: 'mode',
            label: 'Sending mode',
            type: 'select',
            required: true,
            defaultValue: editModeRow?.mode ?? 'approval',
            options: [
              { value: 'draft_only', label: 'draft_only — never dispatch live' },
              { value: 'approval', label: 'approval — require human approval' },
              { value: 'controlled', label: 'controlled — approved steady pacing' },
            ],
          },
          {
            name: 'new_people_a_day',
            label: 'New people / day cap (1–50)',
            type: 'number',
            required: true,
            defaultValue: editModeRow?.new_people_a_day ?? 5,
          },
          {
            name: 'reason',
            label: 'Audit reason',
            required: true,
            placeholder: 'Enabling approved investor outreach via GoDaddy SMTP',
          },
        ]}
        onSubmit={async (vals) => {
          if (!editModeRow) return;
          await api.post(`/api/v2/sending-modes/${editModeRow.area}`, {
            mode: vals.mode,
            new_people_a_day: Number(vals.new_people_a_day || 5),
            reason: vals.reason,
          });
          toast.success(`Updated sending mode for ${editModeRow.area}`);
          void qc.invalidateQueries({ queryKey: ['sending-modes-v2'] });
        }}
      />
    </div>
  );
}
