import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ExternalLink, KeyRound, Mail, Sparkles, Trash2 } from 'lucide-react';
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
  const activeLlm = readyQ.data?.active_llm;
  const geminiCred = creds.find((c: any) => c.name === 'GEMINI_API_KEY') ?? {
    name: 'GEMINI_API_KEY',
    label: 'Gemini API key (free tier supported)',
    placeholder: 'AIza...',
  };
  const smtpHostCred = creds.find((c: any) => c.name === 'SMTP_HOST') ?? {
    name: 'SMTP_HOST',
    label: 'SMTP host (GoDaddy / custom domain)',
    placeholder: 'smtpout.secureserver.net',
  };
  const outreachFeature = features.find((f: any) => f.key === 'outreach_send');

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings & Credentials"
        description="Fernet-encrypted external credentials (Gemini free tier, OpenAI, GoDaddy SMTP, Gmail OAuth, Search, RazorpayX, ERPNext) and live integration readiness."
        actions={
          <Button
            variant="primary"
            size="sm"
            icon={<Sparkles className="h-3.5 w-3.5" />}
            onClick={() => setEditingCred(geminiCred)}
          >
            {geminiCred?.is_set ? 'Update Gemini Key' : 'Set Free Gemini API Key'}
          </Button>
        }
      />

      {/* Active AI Engine Highlight Card */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between rounded-[12px] border border-[var(--line-color)] bg-[var(--table-header)] px-5 py-4">
        <div className="flex items-start gap-3 min-w-0">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-[var(--accent-soft)] text-[var(--accent-ink)]">
            <Sparkles className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-[var(--ink)]">Active AI Outreach Engine</span>
              <StatusBadge
                status={
                  activeLlm?.provider === 'gemini'
                    ? `Gemini · ${activeLlm.model}`
                    : activeLlm?.provider === 'groq'
                      ? `Groq · ${activeLlm.model}`
                      : activeLlm?.provider === 'grok'
                        ? `xAI Grok · ${activeLlm.model}`
                        : activeLlm?.provider === 'openai'
                          ? `OpenAI · ${activeLlm.model}`
                          : 'Local Template Fallback'
                }
                tone={activeLlm?.has_external_llm ? 'ok' : 'warn'}
              />
            </div>
            <p className="mt-1 text-xs text-[var(--muted)]">
              Supports <code className="font-mono">GEMINI_API_KEY</code> (free tier),{' '}
              <code className="font-mono">GROQ_API_KEY</code> (free tier),{' '}
              <code className="font-mono">XAI_API_KEY</code> (xAI Grok), or{' '}
              <code className="font-mono">OPENAI_API_KEY</code>. Takes effect immediately with zero restart.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <a
            href="https://aistudio.google.com/apikey"
            target="_blank"
            rel="noreferrer"
            className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-[var(--line-color)] bg-[var(--surface-inner)] px-3 text-xs font-semibold text-[var(--ink)] hover:bg-[var(--box-hover)] transition-colors"
          >
            Get Free Key
            <ExternalLink className="h-3 w-3" />
          </a>
          <Button size="sm" variant="primary" onClick={() => setEditingCred(geminiCred)}>
            {geminiCred?.is_set ? 'Rotate Key' : 'Paste Key'}
          </Button>
        </div>
      </div>

      {/* Outbound Email (GoDaddy SMTP / Gmail) Card */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between rounded-[12px] border border-[var(--line-color)] bg-[var(--table-header)] px-5 py-4">
        <div className="flex items-start gap-3 min-w-0">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-[var(--accent-soft)] text-[var(--accent-ink)]">
            <Mail className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-semibold text-[var(--ink)]">Outbound Campaign Email</span>
              <StatusBadge
                status={outreachFeature?.ready ? 'Ready' : 'Not configured'}
                tone={outreachFeature?.ready ? 'ok' : 'warn'}
              />
            </div>
            <p className="mt-1 text-xs text-[var(--muted)]">
              For GoDaddy / custom-domain mailboxes, set{' '}
              <code className="font-mono">SMTP_HOST</code>, <code className="font-mono">SMTP_PORT</code>,{' '}
              <code className="font-mono">SMTP_USER</code>, <code className="font-mono">SMTP_PASSWORD</code>, and{' '}
              <code className="font-mono">SMTP_FROM</code> (Workspace:{' '}
              <code className="font-mono">smtpout.secureserver.net:465</code>; M365:{' '}
              <code className="font-mono">smtp.office365.com:587</code>). Add{' '}
              <code className="font-mono">IMAP_HOST</code> (<code className="font-mono">imap.secureserver.net</code>{' '}
              or <code className="font-mono">outlook.office365.com</code>) for automatic reply &amp; bounce sync.
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <Button size="sm" variant="secondary" onClick={() => setEditingCred(smtpHostCred)}>
            {smtpHostCred?.is_set ? 'Update SMTP Host' : 'Configure SMTP'}
          </Button>
        </div>
      </div>

      <Panel title="Feature readiness">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {features.map((f: any) => (
            <div
              key={f.key}
              className="flex items-start justify-between gap-3 rounded-[10px] border border-[var(--line-color)] bg-[var(--table-header)] p-3.5"
            >
              <div className="min-w-0">
                <div className="text-sm font-semibold text-[var(--ink)]">{f.label ?? f.key}</div>
                {!f.ready && f.missing?.length ? (
                  <div className="mt-0.5 text-xs text-[var(--muted)]">
                    {f.note ?? `Missing: ${f.missing.join(', ')}`}
                  </div>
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
          {
            key: 'name',
            header: 'Credential',
            sortable: true,
            render: (r) => (
              <div>
                <div className="font-mono text-xs font-semibold text-[var(--ink)]">{r.name}</div>
                {r.group ? <div className="text-[11px] text-[var(--subtle)]">{r.group}</div> : null}
              </div>
            ),
          },
          {
            key: 'label',
            header: 'Purpose',
            render: (r) => (
              <div>
                <div className="text-xs font-medium text-[var(--ink)]">{r.label ?? r.description ?? '—'}</div>
                {r.help_text ? (
                  <div className="mt-0.5 text-[11px] text-[var(--muted)] max-w-md line-clamp-2">{r.help_text}</div>
                ) : null}
              </div>
            ),
          },
          {
            key: 'is_set',
            header: 'Status',
            render: (r) => (
              <div className="flex items-center gap-2">
                <StatusBadge
                  status={r.is_set || r.configured ? 'configured' : 'missing'}
                  tone={r.is_set || r.configured ? 'ok' : 'warn'}
                />
                {r.hint ? <span className="font-mono text-[11px] text-[var(--subtle)]">{r.hint}</span> : null}
              </div>
            ),
          },
          {
            key: 'actions',
            header: '',
            align: 'right',
            render: (r) => (
              <div className="inline-flex gap-1.5">
                <Button
                  size="sm"
                  variant={r.name === 'GEMINI_API_KEY' && !(r.is_set || r.configured) ? 'primary' : 'secondary'}
                  icon={<KeyRound className="h-3 w-3" />}
                  onClick={() => setEditingCred(r)}
                >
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
        description={
          editingCred?.name === 'GEMINI_API_KEY'
            ? 'Paste your free Google AI Studio key (AIza...). Encrypted with Fernet in PostgreSQL and activated immediately for AI outreach.'
            : 'Stored encrypted with Fernet in PostgreSQL and synced to workers automatically.'
        }
        submitLabel="Save credential"
        fields={[
          {
            name: 'value',
            label: editingCred?.label ?? 'Secret value',
            type: 'password',
            placeholder: editingCred?.placeholder ?? '',
            required: true,
          },
        ]}
        onSubmit={async (vals) => {
          if (!editingCred) return;
          await api.put(`/api/settings/credentials/${encodeURIComponent(editingCred.name)}`, {
            value: vals.value,
            actor: getOperator(),
          });
          toast.success(`${editingCred.name} saved & activated`);
          void qc.invalidateQueries({ queryKey: ['settings-creds'] });
          void qc.invalidateQueries({ queryKey: ['settings-readiness'] });
          void refresh();
        }}
      />
    </div>
  );
}
