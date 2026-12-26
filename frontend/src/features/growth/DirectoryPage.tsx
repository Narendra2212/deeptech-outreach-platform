import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, downloadBlob } from '@/lib/api';

type Kind = 'company' | 'contact' | 'investor' | 'investor_person';

const TABS: { id: Kind; label: string }[] = [
  { id: 'company', label: 'Companies' },
  { id: 'contact', label: 'Contacts' },
  { id: 'investor', label: 'Investors' },
  { id: 'investor_person', label: 'Investor people' },
];

export function DirectoryPage() {
  const [kind, setKind] = useState<Kind>('company');

  const listQ = useQuery({
    queryKey: ['directory', kind],
    queryFn: () => api.get<any>(`/api/directory/${kind}`, { limit: 200 }),
  });

  const rows = Array.isArray(listQ.data) ? listQ.data : (listQ.data?.items ?? listQ.data?.records ?? []);

  const exportCsv = async () => {
    try {
      const blob = await api.file(`/api/directory/${kind}/export`, 'POST');
      downloadBlob(blob, `${kind}-directory.csv`);
      toast.success('CSV exported');
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Export failed');
    }
  };

  return (
    <div>
      <PageHeader
        title="Directory"
        description="Unified company, contact, and investor directory with tags and CSV export."
        actions={
          <Button variant="secondary" size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={() => void exportCsv()}>
            Export CSV
          </Button>
        }
        tabs={TABS}
        activeTab={kind}
        onTabChange={(id) => setKind(id as Kind)}
      />

      <DataTable
        rows={rows}
        loading={listQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        emptyTitle="No directory records"
        columns={[
          { key: 'name', header: 'Name', sortable: true, render: (r) => <span className="font-medium">{r.name ?? r.full_name ?? '—'}</span> },
          { key: 'email', header: 'Email / Domain', render: (r) => <span className="font-mono text-xs text-[var(--muted)]">{r.email ?? r.work_email ?? r.domain ?? r.website ?? '—'}</span> },
          { key: 'org', header: 'Organization / Role', render: (r) => r.title ?? r.company_name ?? r.investor_type ?? r.industry ?? '—' },
          {
            key: 'tags',
            header: 'Tags',
            render: (r) => (
              <div className="flex flex-wrap gap-1">
                {(r.tags ?? []).map((t: string) => (
                  <StatusBadge key={t} status={t} tone="neutral" />
                ))}
              </div>
            ),
          },
        ]}
      />
    </div>
  );
}
