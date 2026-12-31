import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  FlaskConical,
  Mail,
  Save,
  Send,
  ShieldCheck,
  Wand2,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';
import { cn } from '@/lib/cn';
import { useJelly } from '@/lib/jelly';

export interface InspectorEmailRow {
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
  is_approved?: boolean;
  approved_by?: string | null;
  approved_at?: string | null;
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

interface EmailInspectorDrawerProps {
  open: boolean;
  row: InspectorEmailRow | null;
  index: number;
  total: number;
  campaignId: number | null;
  campaignState: string | null;
  audience: 'customers' | 'investors';
  senderAddress?: string | null;
  mailProvider?: string | null;
  mailReady: boolean;
  sendingTest: boolean;
  onClose: () => void;
  onStep: (delta: -1 | 1) => void;
  onSendTest: (recipientId: number) => void;
  onSavedOrApproved: (advanceAfter: boolean) => void;
}

export function EmailInspectorDrawer({
  open,
  row,
  index,
  total,
  campaignId,
  campaignState,
  audience,
  senderAddress,
  mailProvider,
  mailReady,
  sendingTest,
  onClose,
  onStep,
  onSendTest,
  onSavedOrApproved,
}: EmailInspectorDrawerProps) {
  const jelly = useJelly();
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [rewritePrompt, setRewritePrompt] = useState('');
  const [saving, setSaving] = useState(false);
  const [approving, setApproving] = useState(false);
  const [rewriting, setRewriting] = useState(false);

  useEffect(() => {
    if (!row) return;
    setSubject(row.subject);
    setBody(row.body_text || row.body_preview || '');
    setRewritePrompt('');
  }, [row?.recipient_id, row?.subject, row?.body_text, row?.body_preview]);

  const isSentOrLocked =
    row !== null && (row.status === 'sent' || row.status === 'reverted' || row.status === 'ambiguous');
  const initialBody = row ? row.body_text || row.body_preview || '' : '';
  const isDirty = row !== null && (subject !== row.subject || body !== initialBody);
  const isApproved = Boolean(row?.is_approved) && !isDirty;
  const wordCount = body.trim() ? body.trim().split(/\s+/).length : 0;
  const hasNext = index >= 0 && index < total - 1;

  const handleSaveDraft = async () => {
    if (!campaignId || !row || isSentOrLocked) return;
    setSaving(true);
    try {
      await api.patch(`/api/v2/campaigns/${campaignId}/emails/${row.recipient_id}`, {
        subject,
        body_text: body,
      });
      toast.success('Draft saved. Approve it before sending.');
      onSavedOrApproved(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to save draft');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveAndApprove = async (advanceAfter: boolean) => {
    if (!campaignId || !row || isSentOrLocked) return;
    setApproving(true);
    try {
      if (isDirty) {
        await api.patch(`/api/v2/campaigns/${campaignId}/emails/${row.recipient_id}`, {
          subject,
          body_text: body,
        });
      }
      await api.post(`/api/v2/campaigns/${campaignId}/emails/${row.recipient_id}/approve`, {});
      toast.success(
        isDirty
          ? `Draft saved and approved for ${row.full_name}`
          : `Approved email for ${row.full_name}`,
      );
      onSavedOrApproved(advanceAfter);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Unable to approve draft');
    } finally {
      setApproving(false);
    }
  };

  useEffect(() => {
    if (!open || !row) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.key === 'ArrowLeft') {
        e.preventDefault();
        onStep(-1);
      } else if (e.altKey && e.key === 'ArrowRight') {
        e.preventDefault();
        onStep(1);
      } else if (e.altKey && e.key === 'Enter' && !isSentOrLocked) {
        e.preventDefault();
        void handleSaveAndApprove(true);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const handleRewrite = async () => {
    if (!campaignId || !rewritePrompt.trim() || isSentOrLocked) return;
    setRewriting(true);
    jelly.setExpression('thinking', 'Rewriting draft…');
    try {
      const res = await api.post<any>(`/api/v2/campaigns/${campaignId}/ai-rewrite`, {
        character: audience === 'investors' ? 'atlas' : 'scout',
        subject,
        body,
        instruction: rewritePrompt.trim(),
      });
      setBody(res.body);
      if (res.subject) setSubject(res.subject);
      setRewritePrompt('');
      jelly.setExpression(res.passed_guardrails ? 'happy' : 'alert', res.jelly?.message);
      toast.success('Draft updated — review and approve when ready');
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Rewrite failed';
      jelly.setExpression('alert', msg);
      toast.error(msg);
    } finally {
      setRewriting(false);
    }
  };

  return (
    <SlideOver
      open={open && row !== null}
      onClose={onClose}
      title={
        row
          ? `${row.full_name} · ${row.organization}${index >= 0 ? ` (${index + 1} / ${total})` : ''}`
          : 'Email inspector'
      }
      description={
        row
          ? `${row.email}${row.role ? ` · ${row.role}` : ''} · Step ${row.step}`
          : undefined
      }
      width="xl"
      footer={
        row ? (
          <div className="flex w-full flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <Button
                size="sm"
                variant="ghost"
                disabled={index <= 0}
                title="Previous recipient (Alt+Left)"
                icon={<ChevronLeft className="h-3.5 w-3.5" />}
                onClick={() => onStep(-1)}
              >
                Prev
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={!hasNext}
                title="Next recipient (Alt+Right)"
                icon={<ChevronRight className="h-3.5 w-3.5" />}
                onClick={() => onStep(1)}
              >
                Next
              </Button>
              {!isSentOrLocked ? (
                <Button
                  size="sm"
                  variant="secondary"
                  loading={sendingTest}
                  disabled={!mailReady}
                  title={
                    mailReady
                      ? `Send a [TEST] preview to ${senderAddress ?? 'your sender inbox'}`
                      : 'Configure SMTP or Gmail in Settings first'
                  }
                  icon={<FlaskConical className="h-3.5 w-3.5" />}
                  onClick={() => onSendTest(row.recipient_id)}
                >
                  Send test to me
                </Button>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="ghost" onClick={onClose}>
                Close
              </Button>
              {!isSentOrLocked ? (
                <>
                  {isDirty ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      loading={saving}
                      icon={<Save className="h-3.5 w-3.5" />}
                      onClick={() => void handleSaveDraft()}
                    >
                      Save draft
                    </Button>
                  ) : null}
                  {!isApproved ? (
                    <Button
                      size="sm"
                      variant="primary"
                      loading={approving}
                      icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                      onClick={() => void handleSaveAndApprove(false)}
                    >
                      {isDirty ? 'Save & approve' : 'Approve draft'}
                    </Button>
                  ) : null}
                  {hasNext ? (
                    <Button
                      size="sm"
                      variant={isApproved ? 'primary' : 'secondary'}
                      loading={approving}
                      title="Save, approve this email, and move to the next recipient (Alt+Enter)"
                      icon={<ShieldCheck className="h-3.5 w-3.5" />}
                      onClick={() => void handleSaveAndApprove(true)}
                    >
                      {isApproved ? 'Next draft' : 'Approve & next'}
                    </Button>
                  ) : null}
                </>
              ) : null}
            </div>
          </div>
        ) : null
      }
    >
      {row ? (
        <div className="space-y-4">
          {/* Email Envelope & Delivery / Approval Status Header */}
          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-subtle)] p-3.5 space-y-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Mail className="h-3.5 w-3.5 text-[var(--muted)]" />
                <span className="text-[var(--muted)]">From:</span>
                {mailReady && senderAddress ? (
                  <span className="font-mono font-medium text-[var(--ink)]">
                    {senderAddress}{' '}
                    <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--muted)]">
                      {mailProvider ?? 'mail'}
                    </span>
                  </span>
                ) : (
                  <Link
                    to="/system/settings"
                    className="font-medium text-amber-600 underline-offset-2 hover:underline dark:text-amber-400"
                  >
                    Configure sender in Settings →
                  </Link>
                )}
              </div>
              {row.reverted ? (
                <StatusBadge status={`Reverted (${row.reply_class ?? 'reply'})`} tone="ok" />
              ) : row.status === 'sent' ? (
                <StatusBadge status="Sent" tone="info" />
              ) : row.status === 'ambiguous' ? (
                <StatusBadge status="Ambiguous · check mailbox" tone="warn" />
              ) : row.status === 'failed' ? (
                <StatusBadge status="Failed before send" tone="bad" />
              ) : isApproved ? (
                <StatusBadge status="Approved · ready to send" tone="ok" />
              ) : (
                <StatusBadge status="Draft · needs approval" tone="warn" />
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[var(--muted)]">
              <span>
                To:{' '}
                <strong className="font-medium text-[var(--ink)]">{row.full_name}</strong>{' '}
                <span className="font-mono">&lt;{row.email}&gt;</span>
              </span>
              {row.organization && row.organization !== '—' ? (
                <span>
                  Org: <strong className="font-medium text-[var(--ink)]">{row.organization}</strong>
                </span>
              ) : null}
            </div>

            {/* Actionable status explanation */}
            {row.status === 'sent' || row.reverted ? (
              <div className="rounded-lg border border-sky-500/25 bg-sky-500/5 px-3 py-2 text-[11px] text-[var(--ink)] space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold flex items-center gap-1.5">
                    <Send className="h-3 w-3 text-sky-500" />
                    Delivered via {(row.provider ?? 'mail').toUpperCase()}
                    {row.sent_at ? ` · ${formatDateTime(row.sent_at)}` : ''}
                  </span>
                  {row.approved_by ? (
                    <span className="text-[var(--muted)]">Approved by {row.approved_by}</span>
                  ) : null}
                </div>
                {row.thread_id ? (
                  <div className="font-mono text-[10px] text-[var(--muted)]">
                    Thread ID: {row.thread_id}
                  </div>
                ) : null}
                {row.reply_snippet ? (
                  <div className="mt-1 rounded bg-emerald-500/10 px-2 py-1 text-emerald-700 dark:text-emerald-300">
                    Reply: {row.reply_snippet}
                  </div>
                ) : null}
              </div>
            ) : row.status === 'ambiguous' ? (
              <div className="flex items-start gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-800 dark:text-amber-300">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  Provider timed out after dispatch started. Check your Sent folder in Sent History before retrying so this contact is never emailed twice.
                </span>
              </div>
            ) : isApproved ? (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/25 bg-emerald-500/5 px-3 py-1.5 text-[11px] text-emerald-700 dark:text-emerald-300">
                <span className="flex items-center gap-1.5 font-medium">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Approved by {row.approved_by ?? 'operator'}
                  {row.approved_at ? ` · ${formatDateTime(row.approved_at)}` : ''}
                </span>
                <span>
                  {campaignState === 'active'
                    ? 'Ready for Send emails.'
                    : 'Approve & start the campaign to send.'}
                </span>
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-1.5 text-[11px] text-amber-800 dark:text-amber-300">
                <span>
                  {isDirty
                    ? 'Unsaved edits — click "Save & approve" below so this version is cleared to send.'
                    : 'Not yet approved — click "Approve draft" below (or Alt+Enter) before sending.'}
                </span>
              </div>
            )}

            {row.error_detail ? (
              <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-[11px] text-rose-700 dark:text-rose-300">
                Last error: {row.error_detail}
              </div>
            ) : null}
          </div>

          {/* Recipient Context from Excel / Web Scrape */}
          {row.note ? (
            <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-3 text-xs">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                Sheet &amp; research context
              </div>
              <p className="mt-1 whitespace-pre-wrap text-[var(--ink)]">{row.note}</p>
            </div>
          ) : null}

          {/* Subject & Body (Read-only receipt when already sent, editable when queued/failed) */}
          {isSentOrLocked ? (
            <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-4">
              <div>
                <div className="text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                  Subject sent
                </div>
                <div className="mt-1 text-sm font-semibold text-[var(--ink)]">{row.subject}</div>
              </div>
              <div className="border-t border-[var(--border)] pt-3">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                  Message body sent
                </div>
                <pre className="mt-2 whitespace-pre-wrap font-sans text-sm leading-relaxed text-[var(--ink)]">
                  {row.body_text || row.body_preview || '(empty body)'}
                </pre>
              </div>
            </div>
          ) : (
            <>
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="text-xs font-semibold text-[var(--ink)]">Subject</label>
                  {isDirty ? (
                    <span className="text-[11px] font-medium text-amber-600 dark:text-amber-400">
                      Unsaved changes
                    </span>
                  ) : null}
                </div>
                <input
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  className="h-9 w-full rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="text-xs font-semibold text-[var(--ink)]">Email body</label>
                  <span className="text-[11px] text-[var(--muted)] tabular-nums">
                    {wordCount} words
                  </span>
                </div>
                <textarea
                  rows={10}
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  className={cn(
                    'w-full rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] p-3 text-sm leading-relaxed text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none',
                  )}
                />
              </div>

              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-[var(--ink)]">Ask AI to rewrite this draft</span>
                  <span className="text-[11px] text-[var(--muted)]">
                    Keyboard: <kbd className="rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px]">Alt+←/→</kbd> cycle ·{' '}
                    <kbd className="rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px]">Alt+Enter</kbd> approve &amp; next
                  </span>
                </div>
                <div className="flex gap-2">
                  <input
                    value={rewritePrompt}
                    onChange={(e) => setRewritePrompt(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.altKey && rewritePrompt.trim()) {
                        e.preventDefault();
                        void handleRewrite();
                      }
                    }}
                    placeholder="Make it tighter and mention our autonomous drone flight tests"
                    className="h-9 flex-1 rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-xs text-[var(--ink)]"
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    loading={rewriting}
                    disabled={!rewritePrompt.trim()}
                    icon={<Wand2 className="h-3.5 w-3.5" />}
                    onClick={() => void handleRewrite()}
                  >
                    Rewrite
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      ) : null}
    </SlideOver>
  );
}
