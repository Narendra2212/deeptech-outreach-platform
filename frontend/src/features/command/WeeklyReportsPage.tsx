import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CheckCircle, Printer, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate, formatDateTime } from '@/lib/api';

export function WeeklyReportsPage() {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [comment, setComment] = useState('');

  const listQ = useQuery({
    queryKey: ['weekly-reports'],
    queryFn: () => api.get<any>('/api/reports/weekly'),
  });

  const detailQ = useQuery({
    queryKey: ['weekly-report', selectedId],
    queryFn: () => api.get<any>(`/api/reports/weekly/${selectedId}`),
    enabled: selectedId !== null,
  });

  const prepare = useMutation({
    mutationFn: () => api.post('/api/reports/weekly/prepare', {}),
    onSuccess: () => {
      toast.success('Weekly report prepared');
      void qc.invalidateQueries({ queryKey: ['weekly-reports'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const rows = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.reports ?? listQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Weekly reports"
        description="Automated executive roll-ups across pipeline, finance, compliance, and delivery."
        actions={
          <>
            <Button variant="secondary" size="sm" icon={<Printer className="h-3.5 w-3.5" />} onClick={() => window.print()}>
              Print
            </Button>
            <Button variant="primary" size="sm" loading={prepare.isPending} icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => prepare.mutate()}>
              Prepare current week
            </Button>
          </>
        }
      />

      <DataTable
        rows={rows}
        loading={listQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        onRowClick={(r) => setSelectedId(r.id)}
        emptyTitle="No weekly reports yet"
        emptyDescription="Generate this week's executive summary from live database figures."
        columns={[
          { key: 'week_of', header: 'Week', sortable: true, render: (r) => <span className="font-medium tabular-nums">{formatDate(r.week_of ?? r.period_start ?? r.as_of)}</span> },
          { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.status ?? r.state ?? 'draft'} /> },
          { key: 'updated_at', header: 'Updated', render: (r) => <span className="tabular-nums text-xs text-[var(--muted)]">{formatDateTime(r.updated_at ?? r.created_at)}</span> },
        ]}
      />

      <SlideOver
        open={selectedId !== null}
        onClose={() => setSelectedId(null)}
        title={`Weekly report — ${formatDate(detailQ.data?.week_of ?? detailQ.data?.as_of)}`}
        width="xl"
      >
        {detailQ.data ? (
          <div className="space-y-4">
            <div className="flex justify-end">
              <Button
                size="sm"
                variant="primary"
                icon={<CheckCircle className="h-3.5 w-3.5" />}
                onClick={async () => {
                  await api.post(`/api/reports/weekly/${detailQ.data.id}/review`, { as_of: detailQ.data.as_of });
                  toast.success('Report marked reviewed');
                  void qc.invalidateQueries({ queryKey: ['weekly-reports'] });
                  void qc.invalidateQueries({ queryKey: ['weekly-report', selectedId] });
                }}
              >
                Mark reviewed
              </Button>
            </div>
            <Panel title="Report body">
              <pre className="whitespace-pre-wrap font-sans text-sm text-[var(--ink)]">
                {detailQ.data.summary ?? detailQ.data.body ?? JSON.stringify(detailQ.data.sections ?? detailQ.data, null, 2)}
              </pre>
            </Panel>
            <Panel title="Comments">
              <div className="flex gap-2">
                <input
                  value={comment}
                  onChange={(e) => setComment(e.target.value)}
                  placeholder="Add review note…"
                  className="h-8 flex-1 rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-2.5 text-xs"
                />
                <Button
                  size="sm"
                  variant="primary"
                  disabled={!comment.trim()}
                  onClick={async () => {
                    await api.post(`/api/reports/weekly/${detailQ.data.id}/comments`, { text: comment.trim(), section: null });
                    setComment('');
                    toast.success('Comment added');
                    void qc.invalidateQueries({ queryKey: ['weekly-report', selectedId] });
                  }}
                >
                  Post
                </Button>
              </div>
            </Panel>
          </div>
        ) : null}
      </SlideOver>
    </div>
  );
}
