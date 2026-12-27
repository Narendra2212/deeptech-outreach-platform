import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarPlus, Plus, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer, SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';

export function MeetingsPage() {
  const qc = useQueryClient();
  const [everything, setEverything] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [notes, setNotes] = useState('');

  const listQ = useQuery({
    queryKey: ['meetings', everything],
    queryFn: () => api.get<any>('/api/meetings', { everything }),
  });

  const detailQ = useQuery({
    queryKey: ['meeting', selectedId],
    queryFn: async () => {
      const m = await api.get<any>(`/api/meetings/${selectedId}`);
      setNotes(m.notes ?? '');
      return m;
    },
    enabled: selectedId !== null,
  });

  const saveNotes = useMutation({
    mutationFn: ({ id, text }: { id: number; text: string }) => api.patch(`/api/meetings/${id}`, { notes: text }),
    onSuccess: () => {
      toast.success('Notes saved');
      void qc.invalidateQueries({ queryKey: ['meeting', selectedId] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const syncCal = useMutation({
    mutationFn: (id: number) => api.post(`/api/meetings/${id}/calendar`, {}),
    onSuccess: () => {
      toast.success('Synced to Google Calendar');
      void qc.invalidateQueries({ queryKey: ['meeting', selectedId] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const rows = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.meetings ?? listQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Meetings"
        description="Upcoming customer and investor calls, notes, calendar sync, and follow-up outcomes."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => setEverything((v) => !v)}>
              {everything ? 'Show upcoming' : 'Show all'}
            </Button>
            <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreateOpen(true)}>
              Schedule meeting
            </Button>
          </>
        }
      />

      <DataTable
        rows={rows}
        loading={listQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        onRowClick={(r) => setSelectedId(r.id)}
        emptyTitle="No meetings scheduled"
        columns={[
          { key: 'title', header: 'Meeting', sortable: true, render: (r) => <span className="font-medium">{r.title}</span> },
          { key: 'starts_at', header: 'Starts', sortable: true, render: (r) => <span className="tabular-nums text-xs">{formatDateTime(r.starts_at)}</span> },
          { key: 'location', header: 'Location / Link', render: (r) => r.location ?? '—' },
          { key: 'state', header: 'Status', render: (r) => <StatusBadge status={r.state ?? r.status ?? 'scheduled'} /> },
        ]}
      />

      <SlideOver
        open={selectedId !== null}
        onClose={() => setSelectedId(null)}
        title={detailQ.data?.title ?? 'Meeting'}
        description={detailQ.data ? `${formatDateTime(detailQ.data.starts_at)} → ${formatDateTime(detailQ.data.ends_at)}` : undefined}
      >
        {detailQ.data ? (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" icon={<CalendarPlus className="h-3.5 w-3.5" />} onClick={() => syncCal.mutate(detailQ.data.id)}>
                Sync to Calendar
              </Button>
              <Button
                size="sm"
                variant="secondary"
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={async () => {
                  await api.post(`/api/meetings/${detailQ.data.id}/outcome`, { held: true, outcome: notes || 'Completed', actions: [] });
                  toast.success('Outcome recorded');
                  void qc.invalidateQueries({ queryKey: ['meetings'] });
                  void qc.invalidateQueries({ queryKey: ['meeting', selectedId] });
                }}
              >
                Mark held
              </Button>
            </div>
            {detailQ.data.agenda ? (
              <Panel title="Agenda">
                <p className="whitespace-pre-wrap text-sm text-[var(--muted)]">{detailQ.data.agenda}</p>
              </Panel>
            ) : null}
            <Panel title="Notes">
              <textarea
                rows={8}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Capture decisions and action items…"
                className="w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] p-2.5 text-sm text-[var(--ink)]"
              />
              <div className="mt-2 flex justify-end">
                <Button size="sm" variant="primary" onClick={() => saveNotes.mutate({ id: detailQ.data.id, text: notes })}>
                  Save notes
                </Button>
              </div>
            </Panel>
          </div>
        ) : null}
      </SlideOver>

      <FormDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Schedule meeting"
        submitLabel="Create meeting"
        fields={[
          { name: 'title', label: 'Title', required: true },
          { name: 'starts_at', label: 'Starts at', type: 'datetime-local', required: true, span: 1 },
          { name: 'ends_at', label: 'Ends at', type: 'datetime-local', required: true, span: 1 },
          { name: 'location', label: 'Location or video link' },
          { name: 'agenda', label: 'Agenda', type: 'textarea' },
        ]}
        onSubmit={async (vals) => {
          await api.post('/api/meetings', vals);
          toast.success('Meeting scheduled');
          void qc.invalidateQueries({ queryKey: ['meetings'] });
        }}
      />
    </div>
  );
}
