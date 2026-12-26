import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRound, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { FormDrawer } from '@/components/ui/SlideOver';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, getOperator } from '@/lib/api';
import { useAuth } from '@/lib/auth';

export function SettingsPage() {
  const qc = useQueryClient();
  const { refresh } = useAuth();
  const [editingCred, setEditingCred] = useState<any | null>(null);

  const credsQ = useQuery({
    queryKey: ['settings-creds'],
    queryFn: () => api.get<any>('/api/settings/credentials'),
  });
  const readyQ = useQuery({
    queryKey: ['settings-readiness'],
    queryFn: () => api.get<any>('/api/settings/readiness'),
  });

  const creds = Array.isArray(credsQ.data) ? credsQ.data : (credsQ.data?.credentials ?? credsQ.data?.items ?? []);
  const features = readyQ.data?.features ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings & Credentials"
        description="Fernet-encrypted external credentials (OpenAI, Gmail, Search, RazorpayX, ERPNext) and live integration readiness."
      />

      <Panel title="Feature readiness">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {features.map((f: any) => (
            <div key={f.key} className="flex items-start justify-between gap-3 rounded-md border border-[var(--border)] bg-[var(--canvas)] p-3">
              <div className="min-w-0">
                <div className="text-sm font-medium text-[var(--ink)]">{f.label ?? f.key}</div>
                {!f.ready && f.missing?.length ? (
                  <div className="mt-0.5 text-xs text-[var(--muted)]">Missing: {f.missing.join(', ')}</div>
                ) : (
                  <div className="mt-0.5 text-xs text-[var(--subtle)]">{f.note ?? 'Configured'}</div>
                )}
              </div>
              <StatusBadge status={f.ready ? 'ready' : 'missing'} tone={f.ready ? 'ok' : 'warn'} />
            </div>
          ))}
        </div>
      </Panel>

      <DataTable
        rows={creds}
        loading={credsQ.isLoading}
        rowKey={(r, i) => r.name ?? i}
        emptyTitle="No credentials listed"
        columns={[
          { key: 'name', header: 'Credential', sortable: true, render: (r) => <span className="font-mono text-xs font-medium">{r.name}</span> },
          { key: 'label', header: 'Purpose', render: (r) => r.label ?? r.description ?? '—' },
          { key: 'is_set', header: 'Status', render: (r) => <StatusBadge status={r.is_set || r.configured ? 'configured' : 'missing'} tone={r.is_set || r.configured ? 'ok' : 'warn'} /> },
          {
            key: 'actions',
            header: '',
            align: 'right',
            render: (r) => (
              <div className="inline-flex gap-1.5">
                <Button size="sm" variant="secondary" icon={<KeyRound className="h-3 w-3" />} onClick={() => setEditingCred(r)}>
                  {r.is_set || r.configured ? 'Update' : 'Set'}
                </Button>
                {r.is_set || r.configured ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<Trash2 className="h-3 w-3" />}
                    onClick={async () => {
                      await api.del(`/api/settings/credentials/${encodeURIComponent(r.name)}`, { actor: getOperator() });
                      toast.success(`${r.name} cleared`);
                      void qc.invalidateQueries({ queryKey: ['settings-creds'] });
                      void qc.invalidateQueries({ queryKey: ['settings-readiness'] });
                      void refresh();
                    }}
                  >
                    Clear
                  </Button>
                ) : null}
              </div>
            ),
          },
        ]}
      />

      <FormDrawer
        open={editingCred !== null}
        onClose={() => setEditingCred(null)}
        title={`Set ${editingCred?.name ?? 'credential'}`}
        description="Stored encrypted with Fernet in PostgreSQL and synced to workers automatically."
        submitLabel="Save credential"
        fields={[{ name: 'value', label: 'Secret value', type: 'password', required: true }]}
        onSubmit={async (vals) => {
          if (!editingCred) return;
          await api.put(`/api/settings/credentials/${encodeURIComponent(editingCred.name)}`, {
            value: vals.value,
            actor: getOperator(),
          });
          toast.success(`${editingCred.name} saved`);
          void qc.invalidateQueries({ queryKey: ['settings-creds'] });
          void qc.invalidateQueries({ queryKey: ['settings-readiness'] });
          void refresh();
        }}
      />
    </div>
  );
}
