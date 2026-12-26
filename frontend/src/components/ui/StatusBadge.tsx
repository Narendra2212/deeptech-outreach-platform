import { cn } from '@/lib/cn';

export type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'neutral';

const OK_STATUSES = new Set([
  'approved', 'sent', 'active', 'done', 'completed', 'won', 'closed_won', 'paid',
  'verified', 'ready', 'healthy', 'succeeded', 'success', 'enabled', 'published',
  'committed', 'reconciled', 'filed', 'matched', 'open', 'live', 'passed', 'eligible',
  'connected', 'synced', 'accepted', 'invested', 'awarded', 'signed',
]);

const WARN_STATUSES = new Set([
  'under_review', 'pending', 'pending_review', 'pending_approval', 'reserved',
  'in_progress', 'running', 'queued', 'scheduled', 'paused', 'waiting', 'partial',
  'due_soon', 'expiring', 'rehearsal', 'review', 'negotiating', 'contacted',
  'diligence', 'term_sheet', 'submitted', 'shortlisted', 'warning', 'stale',
]);

const BAD_STATUSES = new Set([
  'rejected', 'failed', 'failed_safe', 'error', 'overdue', 'expired', 'blocked',
  'lost', 'closed_lost', 'declined', 'ambiguous', 'disabled', 'suspended',
  'revoked', 'critical', 'ineligible', 'bounced', 'unsubscribed', 'cancelled',
]);

const INFO_STATUSES = new Set([
  'draft', 'new', 'identified', 'researching', 'discovered', 'planned',
  'backlog', 'lead', 'prospect', 'qualified', 'proposal', 'info', 'unmatched',
]);

export function inferTone(status: string | null | undefined): Tone {
  if (!status) return 'neutral';
  const key = String(status).toLowerCase().trim().replace(/[\s-]+/g, '_');
  if (OK_STATUSES.has(key)) return 'ok';
  if (WARN_STATUSES.has(key)) return 'warn';
  if (BAD_STATUSES.has(key)) return 'bad';
  if (INFO_STATUSES.has(key)) return 'info';
  return 'neutral';
}

const toneClasses: Record<Tone, string> = {
  ok: 'bg-[var(--ok-bg)] text-[var(--ok-ink)] border-[var(--ok-border)]',
  warn: 'bg-[var(--warn-bg)] text-[var(--warn-ink)] border-[var(--warn-border)]',
  bad: 'bg-[var(--bad-bg)] text-[var(--bad-ink)] border-[var(--bad-border)]',
  info: 'bg-[var(--info-bg)] text-[var(--info-ink)] border-[var(--info-border)]',
  neutral: 'bg-[var(--surface-subtle)] text-[var(--muted)] border-[var(--border)]',
};

interface StatusBadgeProps {
  status: string | null | undefined;
  tone?: Tone;
  className?: string;
}

export function StatusBadge({ status, tone, className }: StatusBadgeProps) {
  const label = status ? String(status).replace(/_/g, ' ') : '—';
  const resolved = tone ?? inferTone(status);
  return (
    <span
      className={cn(
        'inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium capitalize leading-4 whitespace-nowrap',
        toneClasses[resolved],
        className,
      )}
    >
      {label}
    </span>
  );
}
