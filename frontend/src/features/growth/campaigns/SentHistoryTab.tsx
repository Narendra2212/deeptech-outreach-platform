import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { Panel } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api } from '@/lib/api';

export function SentHistoryTab() {
  const [sentSearch, setSentSearch] = useState('');

  const sentHistoryQ = useQuery({
    queryKey: ['sent-history-v2', sentSearch],
    queryFn: () =>
      api.get<{ cooldown_days: number; total: number; items: any[] }>(
        `/api/v2/campaigns/sent-history?days=90&limit=200${
          sentSearch.trim() ? `&search=${encodeURIComponent(sentSearch.trim())}` : ''
        }`,
      ),
  });

  return (
    <div className="space-y-4">
      <Panel
        title="Duplicate-Send Cooldown & Sent Ledger"
        description={`All emails recorded in send_ledger across campaigns. Guardrail active: the same email address will not be emailed again within ${
          sentHistoryQ.data?.cooldown_days ?? 7
        } days (configure via OUTREACH_COOLDOWN_DAYS).`}
      >
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={sentSearch}
            onChange={(e) => setSentSearch(e.target.value)}
            placeholder="Filter by recipient email…"
            className="w-72 rounded-[8px] border border-[var(--line-color)] bg-[var(--surface-inner)] px-3 py-1.5 text-xs text-[var(--ink)]"
          />
          <Button size="sm" variant="secondary" onClick={() => void sentHistoryQ.refetch()}>
            Refresh
          </Button>
        </div>
      </Panel>
      <DataTable
        rows={sentHistoryQ.data?.items ?? []}
        loading={sentHistoryQ.isLoading}
        rowKey={(r, i) => r.ledger_id ?? i}
        emptyTitle="No emails sent yet"
        columns={[
          {
            key: 'recipient_email',
            header: 'Recipient',
            render: (r) => <span className="font-mono text-xs">{r.recipient_email}</span>,
          },
          {
            key: 'campaign_name',
            header: 'Campaign',
            render: (r) => <span className="text-xs">{r.campaign_name ?? '—'}</span>,
          },
          {
            key: 'subject',
            header: 'Subject',
            render: (r) => <span className="text-xs text-[var(--muted)]">{r.subject ?? '—'}</span>,
          },
          {
            key: 'provider',
            header: 'Channel',
            render: (r) => <span className="font-mono text-xs">{r.provider}</span>,
          },
          { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status} /> },
          {
            key: 'sent_at',
            header: 'Sent / Reserved At',
            render: (r) => (
              <span className="text-xs text-[var(--muted)]">{r.sent_at ?? r.reserved_at ?? '—'}</span>
            ),
          },
        ]}
      />
    </div>
  );
}
