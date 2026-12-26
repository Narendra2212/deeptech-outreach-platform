import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, Download, Save } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, downloadBlob, formatDateTime } from '@/lib/api';

export function PapersPage() {
  const qc = useQueryClient();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [body, setBody] = useState('');

  const listQ = useQuery({
    queryKey: ['papers'],
    queryFn: () => api.get<any>('/api/papers'),
  });

  const detailQ = useQuery({
    queryKey: ['paper', selectedId],
    queryFn: async () => {
      const p = await api.get<any>(`/api/papers/${selectedId}`);
      setBody(p.body ?? '');
      return p;
    },
    enabled: selectedId !== null,
  });

  const papers = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.papers ?? listQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Prepared papers"
        description="AI-prepared memos, investor updates, and operational briefs generated from company records."
      />

      <DataTable
        rows={papers}
        loading={listQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        onRowClick={(r) => setSelectedId(r.id)}
        emptyTitle="No prepared papers yet"
        columns={[
          { key: 'title', header: 'Paper', sortable: true, render: (r) => <span className="font-medium">{r.title ?? r.key}</span> },
          { key: 'state', header: 'State', render: (r) => <StatusBadge status={r.state ?? 'draft'} /> },
          { key: 'updated_at', header: 'Updated', render: (r) => <span className="text-xs tabular-nums text-[var(--muted)]">{formatDateTime(r.updated_at ?? r.created_at)}</span> },
        ]}
      />

      <SlideOver
        open={selectedId !== null}
        onClose={() => setSelectedId(null)}
        title={detailQ.data?.title ?? 'Prepared paper'}
        width="xl"
        footer={
          detailQ.data ? (
            <>
              <Button
                variant="secondary"
                size="sm"
                icon={<Copy className="h-3.5 w-3.5" />}
                onClick={() => {
                  void navigator.clipboard.writeText(body);
                  toast.success('Copied to clipboard');
                }}
              >
                Copy
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<Download className="h-3.5 w-3.5" />}
                onClick={() => downloadBlob(new Blob([body], { type: 'text/markdown' }), `${detailQ.data.key ?? 'paper'}.md`)}
              >
                Download .md
              </Button>
              <Button
                variant="primary"
                size="sm"
                icon={<Save className="h-3.5 w-3.5" />}
                onClick={async () => {
                  await api.patch(`/api/papers/${detailQ.data.id}`, { body });
                  toast.success('Paper saved');
                  void qc.invalidateQueries({ queryKey: ['papers'] });
                }}
              >
                Save changes
              </Button>
            </>
          ) : null
        }
      >
        <textarea
          rows={22}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          className="w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] p-3 font-mono text-xs leading-relaxed text-[var(--ink)]"
        />
      </SlideOver>
    </div>
  );
}
