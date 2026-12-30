import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDate } from '@/lib/api';

export function CompanyPage() {
  const qc = useQueryClient();
  const [editing, setEditing] = useState<any | null>(null);

  const profileQ = useQuery({
    queryKey: ['company-profile'],
    queryFn: () => api.get<any>('/api/company/profile'),
  });

  const facts = Array.isArray(profileQ.data) ? profileQ.data : (profileQ.data?.facts ?? profileQ.data?.items ?? []);

  return (
    <div>
      <PageHeader
        title="Company profile"
        description="Verified company facts (TRL, incorporation, sectors, funding history) used for grant eligibility and AI drafting."
      />

      <DataTable
        rows={facts}
        loading={profileQ.isLoading}
        rowKey={(r, i) => r.key ?? i}
        emptyTitle="No company facts recorded"
        columns={[
          { key: 'label', header: 'Fact', sortable: true, render: (r) => <span className="font-medium">{r.label ?? r.key}</span> },
          {
            key: 'value',
            header: 'Value',
            render: (r) => (
              <span className="text-sm text-[var(--ink)]">
                {typeof r.value === 'object' ? JSON.stringify(r.value) : String(r.value ?? '—')}
              </span>
            ),
          },
          { key: 'status', header: 'Verification', render: (r) => <StatusBadge status={r.status ?? 'unverified'} /> },
          { key: 'as_of', header: 'As of', render: (r) => formatDate(r.as_of ?? r.updated_at) },
          {
            key: 'edit',
            header: '',
            align: 'right',
            render: (r) => (
              <Button size="sm" variant="secondary" onClick={() => setEditing(r)}>
                Edit
              </Button>
            ),
          },
        ]}
      />

      <FormDrawer
        open={editing !== null}
        onClose={() => setEditing(null)}
        title={`Edit ${editing?.label ?? editing?.key ?? 'fact'}`}
        submitLabel="Save fact"
        fields={[
          { name: 'value', label: 'Value', required: true, defaultValue: typeof editing?.value === 'object' ? JSON.stringify(editing?.value) : String(editing?.value ?? '') },
          {
            name: 'status',
            label: 'Status',
            type: 'select',
            defaultValue: editing?.status ?? 'unverified',
            options: ['unverified', 'verified', 'assumption', 'plan'],
            span: 1,
          },
          { name: 'as_of', label: 'As of date', type: 'date', defaultValue: editing?.as_of ?? '', span: 1 },
          { name: 'evidence', label: 'Evidence note', defaultValue: editing?.evidence ?? '' },
          { name: 'source_url', label: 'Source URL', defaultValue: editing?.source_url ?? '' },
        ]}
        onSubmit={async (vals) => {
          if (!editing) return;
          await api.put(`/api/company/profile/${editing.key}`, vals);
          toast.success('Company fact updated');
          void qc.invalidateQueries({ queryKey: ['company-profile'] });
        }}
      />
    </div>
  );
}
