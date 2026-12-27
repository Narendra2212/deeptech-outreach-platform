import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { SlideOver } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api } from '@/lib/api';

export function SkillsPage() {
  const [selectedName, setSelectedName] = useState<string | null>(null);

  const listQ = useQuery({
    queryKey: ['skills'],
    queryFn: () => api.get<any>('/api/skills'),
  });

  const detailQ = useQuery({
    queryKey: ['skill', selectedName],
    queryFn: () => api.get<any>(`/api/skills/${encodeURIComponent(selectedName!)}`),
    enabled: selectedName !== null,
  });

  const skills = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.skills ?? listQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Skills"
        description="Reusable AI instruction packs and domain playbooks loaded by platform agents."
      />

      <DataTable
        rows={skills}
        loading={listQ.isLoading}
        rowKey={(r, i) => r.name ?? i}
        onRowClick={(r) => setSelectedName(r.name)}
        emptyTitle="No skills available"
        columns={[
          { key: 'name', header: 'Skill', sortable: true, render: (r) => <span className="font-medium font-mono text-xs">{r.name}</span> },
          { key: 'pack', header: 'Pack', render: (r) => <StatusBadge status={r.pack ?? 'core'} tone="neutral" /> },
          { key: 'description', header: 'Description', render: (r) => <span className="text-xs text-[var(--muted)]">{r.description ?? '—'}</span> },
        ]}
      />

      <SlideOver
        open={selectedName !== null}
        onClose={() => setSelectedName(null)}
        title={selectedName ?? 'Skill'}
        width="xl"
      >
        <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-[var(--ink)]">
          {detailQ.data?.body ?? detailQ.data?.content ?? (detailQ.isLoading ? 'Loading…' : '—')}
        </pre>
      </SlideOver>
    </div>
  );
}
