import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  AlertTriangle,
  Inbox,
  Mail,
  RefreshCw,
  Send,
  ShieldCheck,
} from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { Panel } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';
import { cn } from '@/lib/cn';

interface SentLedgerItem {
  ledger_id: number;
  campaign_id?: number | null;
  campaign_name?: string | null;
  recipient_email: string;
  recipient_name?: string | null;
  organization?: string | null;
  subject?: string | null;
  body_text?: string | null;
  sequence_step: number;
  provider: string;
  status: string;
  sent_at?: string | null;
  reserved_at?: string | null;
  thread_id?: string | null;
  rfc_message_id?: string | null;
  approved_by?: string | null;
  approved_at?: string | null;
  error_detail?: string | null;
}

interface MailboxMessageItem {
  provider_message_id: string;
  folder: 'sent' | 'inbox';
  sender: string;
  recipient: string;
  subject: string;
  body_text: string;
  snippet: string;
  sent_at: string;
  thread_id?: string | null;
  rfc_message_id?: string | null;
}

interface MailboxHistoryPayload {
  supported: boolean;
  provider: string;
  folder: 'sent' | 'inbox';
  account?: string | null;
  reason?: string | null;
  total: number;
  items: MailboxMessageItem[];
}

export function SentHistoryTab() {
  const [source, setSource] = useState<'ledger' | 'mailbox'>('ledger');
  const [sentSearch, setSentSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [mailboxFolder, setMailboxFolder] = useState<'sent' | 'inbox'>('sent');
  const [selectedLedger, setSelectedLedger] = useState<SentLedgerItem | null>(null);
  const [selectedMailbox, setSelectedMailbox] = useState<MailboxMessageItem | null>(null);

  const sentHistoryQ = useQuery({
    queryKey: ['sent-history-v2', sentSearch, statusFilter],
    queryFn: () => {
      const qs = new URLSearchParams({ days: '90', limit: '200' });
      if (sentSearch.trim()) qs.set('search', sentSearch.trim());
      if (statusFilter) qs.set('status', statusFilter);
      return api.get<{ cooldown_days: number; total: number; items: SentLedgerItem[] }>(
        `/api/v2/campaigns/sent-history?${qs.toString()}`,
      );
    },
    enabled: source === 'ledger',
  });

  const mailboxQ = useQuery({
    queryKey: ['mailbox-history-v2', mailboxFolder],
    queryFn: () =>
      api.get<MailboxHistoryPayload>(
        `/api/v2/campaigns/mailbox-history?folder=${mailboxFolder}&limit=30`,
      ),
    enabled: source === 'mailbox',
  });

  return (
    <div className="space-y-4">
      <Panel
        title="Sent History & Live Mailbox"
        description={`Inspect every email sent by your campaigns (with ${
          sentHistoryQ.data?.cooldown_days ?? 7
        }-day duplicate-send cooldown protection) or fetch live Sent & Inbox history directly from your connected IMAP / Gmail mailbox.`}
        actions={
          <div className="flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-1">
            <button
              type="button"
              onClick={() => setSource('ledger')}
              className={cn(
                'flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer',
                source === 'ledger'
                  ? 'bg-[var(--accent)] text-white'
                  : 'text-[var(--muted)] hover:text-[var(--ink)]',
              )}
            >
              <Send className="h-3.5 w-3.5" />
              Campaign sent ledger
            </button>
            <button
              type="button"
              onClick={() => setSource('mailbox')}
              className={cn(
                'flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors cursor-pointer',
                source === 'mailbox'
                  ? 'bg-[var(--accent)] text-white'
                  : 'text-[var(--muted)] hover:text-[var(--ink)]',
              )}
            >
              <Inbox className="h-3.5 w-3.5" />
              Live mailbox (IMAP / Gmail)
            </button>
          </div>
        }
      >
        {source === 'ledger' ? (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <input
                type="text"
                value={sentSearch}
                onChange={(e) => setSentSearch(e.target.value)}
                placeholder="Search recipient email or subject"
                className="w-72 rounded-xl border border-[var(--border-strong)] bg-[var(--canvas)] px-3 py-1.5 text-xs text-[var(--ink)]"
              />
              <div className="flex items-center gap-1">
                {[
                  { id: '', label: 'All' },
                  { id: 'sent', label: 'Sent' },
                  { id: 'failed_pre_dispatch', label: 'Failed' },
                  { id: 'ambiguous', label: 'Ambiguous' },
                ].map((opt) => (
                  <button
                    key={opt.id || 'all'}
                    type="button"
                    onClick={() => setStatusFilter(opt.id)}
                    className={cn(
                      'rounded-lg px-2.5 py-1 text-xs font-semibold cursor-pointer',
                      statusFilter === opt.id
                        ? 'bg-[var(--accent)] text-white'
                        : 'bg-[var(--surface-subtle)] text-[var(--muted)] hover:text-[var(--ink)]',
                    )}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
            <Button
              size="sm"
              variant="secondary"
              loading={sentHistoryQ.isFetching}
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void sentHistoryQ.refetch()}
            >
              Refresh
            </Button>
          </div>
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setMailboxFolder('sent')}
                className={cn(
                  'rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer',
                  mailboxFolder === 'sent'
                    ? 'bg-[var(--accent)] text-white'
                    : 'bg-[var(--surface-subtle)] text-[var(--muted)] hover:text-[var(--ink)]',
                )}
              >
                Sent folder
              </button>
              <button
                type="button"
                onClick={() => setMailboxFolder('inbox')}
                className={cn(
                  'rounded-lg px-3 py-1.5 text-xs font-semibold cursor-pointer',
                  mailboxFolder === 'inbox'
                    ? 'bg-[var(--accent)] text-white'
                    : 'bg-[var(--surface-subtle)] text-[var(--muted)] hover:text-[var(--ink)]',
                )}
              >
                Inbox folder
              </button>
              {mailboxQ.data?.account ? (
                <span className="font-mono text-[11px] text-[var(--muted)]">
                  Account: {mailboxQ.data.account} ({mailboxQ.data.provider.toUpperCase()})
                </span>
              ) : null}
            </div>
            <Button
              size="sm"
              variant="primary"
              loading={mailboxQ.isFetching}
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void mailboxQ.refetch()}
            >
              Fetch from mailbox
            </Button>
          </div>
        )}
      </Panel>

      {source === 'ledger' ? (
        <DataTable
          rows={sentHistoryQ.data?.items ?? []}
          loading={sentHistoryQ.isLoading}
          rowKey={(r, i) => r.ledger_id ?? i}
          onRowClick={(r) => setSelectedLedger(r)}
          emptyTitle="No sent emails yet"
          emptyDescription="Approve a campaign and send emails to see every recipient, full message copy, and delivery status here."
          columns={[
            {
              key: 'recipient_email',
              header: 'Sent to',
              render: (r) => (
                <div>
                  <div className="font-semibold text-xs text-[var(--ink)]">
                    {r.recipient_name || r.recipient_email}
                    {r.organization ? (
                      <span className="font-normal text-[var(--muted)]"> · {r.organization}</span>
                    ) : null}
                  </div>
                  <div className="font-mono text-[11px] text-[var(--muted)]">
                    {r.recipient_email}
                  </div>
                </div>
              ),
            },
            {
              key: 'campaign_name',
              header: 'Campaign',
              render: (r) => (
                <div className="text-xs">
                  <div>{r.campaign_name ?? '—'}</div>
                  <div className="text-[10px] text-[var(--muted)]">Step {r.sequence_step}</div>
                </div>
              ),
            },
            {
              key: 'subject',
              header: 'Subject',
              render: (r) => (
                <div className="max-w-xs truncate text-xs text-[var(--ink)]" title={r.subject ?? ''}>
                  {r.subject ?? '—'}
                </div>
              ),
            },
            {
              key: 'approved_by',
              header: 'Approved by',
              render: (r) => (
                <span className="text-xs text-[var(--muted)]">{r.approved_by ?? '—'}</span>
              ),
            },
            {
              key: 'provider',
              header: 'Channel',
              render: (r) => (
                <span className="font-mono text-[11px] uppercase text-[var(--muted)]">
                  {r.provider}
                </span>
              ),
            },
            {
              key: 'status',
              header: 'Status',
              render: (r) => (
                <StatusBadge
                  status={r.status.replace(/_/g, ' ')}
                  tone={
                    r.status === 'sent'
                      ? 'ok'
                      : r.status === 'ambiguous'
                        ? 'warn'
                        : r.status.includes('failed')
                          ? 'bad'
                          : 'neutral'
                  }
                />
              ),
            },
            {
              key: 'sent_at',
              header: 'Sent at',
              render: (r) => (
                <span className="text-xs tabular-nums text-[var(--muted)]">
                  {r.sent_at
                    ? formatDateTime(r.sent_at)
                    : r.reserved_at
                      ? formatDateTime(r.reserved_at)
                      : '—'}
                </span>
              ),
            },
          ]}
        />
      ) : mailboxQ.data && !mailboxQ.data.supported ? (
        <div className="rounded-2xl border border-amber-500/35 bg-amber-500/5 p-5 space-y-3 text-xs">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
            <div className="space-y-1">
              <div className="text-sm font-semibold text-[var(--ink)]">
                Live mailbox reading needs IMAP configured
              </div>
              <p className="text-[var(--muted)] leading-relaxed">{mailboxQ.data.reason}</p>
            </div>
          </div>
          <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-3 font-mono text-[11px] text-[var(--ink)] space-y-1">
            <div>GoDaddy Workspace: IMAP_HOST=imap.secureserver.net · IMAP_PORT=993</div>
            <div>GoDaddy Microsoft 365: IMAP_HOST=outlook.office365.com · IMAP_PORT=993</div>
          </div>
          <Link
            to="/system/settings"
            className="inline-flex items-center gap-1.5 font-semibold text-[var(--accent)] underline-offset-2 hover:underline"
          >
            Add IMAP settings →
          </Link>
        </div>
      ) : (
        <div className="space-y-3">
          {mailboxQ.data?.reason ? (
            <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-800 dark:text-amber-300">
              {mailboxQ.data.reason}
            </div>
          ) : null}
          <DataTable
            rows={mailboxQ.data?.items ?? []}
            loading={mailboxQ.isLoading}
            rowKey={(r, i) => r.provider_message_id ?? i}
            onRowClick={(r) => setSelectedMailbox(r)}
            emptyTitle={`No messages found in ${mailboxFolder}`}
            emptyDescription="Click 'Fetch from mailbox' to load the latest messages directly from your mail server."
            columns={[
              {
                key: 'counterparty',
                header: mailboxFolder === 'sent' ? 'To' : 'From',
                render: (r) => (
                  <span className="font-mono text-xs text-[var(--ink)]">
                    {mailboxFolder === 'sent' ? r.recipient : r.sender}
                  </span>
                ),
              },
              {
                key: 'subject',
                header: 'Subject',
                render: (r) => (
                  <div className="max-w-sm">
                    <div className="truncate text-xs font-semibold text-[var(--ink)]">
                      {r.subject}
                    </div>
                    {r.snippet ? (
                      <div className="truncate text-[11px] text-[var(--muted)]">{r.snippet}</div>
                    ) : null}
                  </div>
                ),
              },
              {
                key: 'sent_at',
                header: 'Date',
                render: (r) => (
                  <span className="text-xs tabular-nums text-[var(--muted)]">
                    {formatDateTime(r.sent_at)}
                  </span>
                ),
              },
            ]}
          />
        </div>
      )}

      {/* Sent Ledger Detail Viewer */}
      <SlideOver
        open={selectedLedger !== null}
        onClose={() => setSelectedLedger(null)}
        title={selectedLedger?.subject || 'Sent email details'}
        description={
          selectedLedger
            ? `To: ${selectedLedger.recipient_name ? `${selectedLedger.recipient_name} ` : ''}<${selectedLedger.recipient_email}>`
            : undefined
        }
        width="xl"
        footer={
          <Button size="sm" variant="secondary" onClick={() => setSelectedLedger(null)}>
            Close
          </Button>
        }
      >
        {selectedLedger ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-subtle)] p-3.5 text-xs space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Mail className="h-3.5 w-3.5 text-[var(--muted)]" />
                  <span className="font-semibold text-[var(--ink)]">
                    {selectedLedger.recipient_name || selectedLedger.recipient_email}
                  </span>
                  {selectedLedger.organization ? (
                    <span className="text-[var(--muted)]">· {selectedLedger.organization}</span>
                  ) : null}
                </div>
                <StatusBadge
                  status={selectedLedger.status.replace(/_/g, ' ')}
                  tone={selectedLedger.status === 'sent' ? 'ok' : 'warn'}
                />
              </div>
              <div className="grid grid-cols-1 gap-1 sm:grid-cols-2 text-[var(--muted)]">
                <div>
                  Recipient:{' '}
                  <span className="font-mono text-[var(--ink)]">
                    {selectedLedger.recipient_email}
                  </span>
                </div>
                <div>
                  Campaign:{' '}
                  <span className="text-[var(--ink)]">
                    {selectedLedger.campaign_name ?? '—'} (Step {selectedLedger.sequence_step})
                  </span>
                </div>
                <div>
                  Sent at:{' '}
                  <span className="tabular-nums text-[var(--ink)]">
                    {selectedLedger.sent_at
                      ? formatDateTime(selectedLedger.sent_at)
                      : selectedLedger.reserved_at
                        ? formatDateTime(selectedLedger.reserved_at)
                        : '—'}
                  </span>
                </div>
                <div>
                  Channel:{' '}
                  <span className="font-mono uppercase text-[var(--ink)]">
                    {selectedLedger.provider}
                  </span>
                </div>
              </div>
              {selectedLedger.approved_by ? (
                <div className="flex items-center gap-1.5 text-emerald-700 dark:text-emerald-300">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Approved by {selectedLedger.approved_by}
                  {selectedLedger.approved_at
                    ? ` · ${formatDateTime(selectedLedger.approved_at)}`
                    : ''}
                </div>
              ) : null}
              {selectedLedger.rfc_message_id || selectedLedger.thread_id ? (
                <div className="font-mono text-[10px] text-[var(--muted)] break-all">
                  Message-ID: {selectedLedger.rfc_message_id || selectedLedger.thread_id}
                </div>
              ) : null}
              {selectedLedger.error_detail ? (
                <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-2.5 py-1.5 text-rose-700 dark:text-rose-300">
                  Error: {selectedLedger.error_detail}
                </div>
              ) : null}
            </div>

            <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-4">
              <div className="text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
                Message body
              </div>
              <pre className="mt-2 whitespace-pre-wrap font-sans text-sm leading-relaxed text-[var(--ink)]">
                {selectedLedger.body_text || '(Message body not recorded)'}
              </pre>
            </div>
          </div>
        ) : null}
      </SlideOver>

      {/* Live Mailbox Message Viewer */}
      <SlideOver
        open={selectedMailbox !== null}
        onClose={() => setSelectedMailbox(null)}
        title={selectedMailbox?.subject || 'Mailbox message'}
        description={
          selectedMailbox
            ? `${selectedMailbox.sender} → ${selectedMailbox.recipient}`
            : undefined
        }
        width="xl"
        footer={
          <Button size="sm" variant="secondary" onClick={() => setSelectedMailbox(null)}>
            Close
          </Button>
        }
      >
        {selectedMailbox ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-subtle)] p-3.5 text-xs space-y-1.5">
              <div>
                <span className="text-[var(--muted)]">From: </span>
                <span className="font-mono text-[var(--ink)]">{selectedMailbox.sender}</span>
              </div>
              <div>
                <span className="text-[var(--muted)]">To: </span>
                <span className="font-mono text-[var(--ink)]">{selectedMailbox.recipient}</span>
              </div>
              <div>
                <span className="text-[var(--muted)]">Date: </span>
                <span className="tabular-nums text-[var(--ink)]">
                  {formatDateTime(selectedMailbox.sent_at)}
                </span>
              </div>
              {selectedMailbox.rfc_message_id ? (
                <div className="font-mono text-[10px] text-[var(--muted)] break-all">
                  Message-ID: {selectedMailbox.rfc_message_id}
                </div>
              ) : null}
            </div>
            <div className="rounded-xl border border-[var(--border)] bg-[var(--canvas)] p-4">
              <pre className="whitespace-pre-wrap font-sans text-sm leading-relaxed text-[var(--ink)]">
                {selectedMailbox.body_text || selectedMailbox.snippet || '(empty message)'}
              </pre>
            </div>
          </div>
        ) : null}
      </SlideOver>
    </div>
  );
}
