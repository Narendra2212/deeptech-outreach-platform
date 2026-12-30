import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { LogOut, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatDateTime } from '@/lib/api';
import { useAuth } from '@/lib/auth';

export function AccountPage() {
  const qc = useQueryClient();
  const { user, signOut } = useAuth();
  const [currentPw, setCurrentPw] = useState('');
  const [newPw, setNewPw] = useState('');

  const accountQ = useQuery({
    queryKey: ['my-account'],
    queryFn: () => api.get<any>('/api/auth/account'),
  });

  const acc = accountQ.data ?? {};
  const sessions = acc.sessions ?? [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="My account"
        description="Profile details, password security, two-step verification, and active sessions."
      />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Panel title="Profile">
          <dl className="space-y-2.5 text-sm">
            <div className="flex justify-between">
              <dt className="text-[var(--muted)]">Name</dt>
              <dd className="font-medium text-[var(--ink)]">{acc.full_name ?? user?.full_name ?? user?.name ?? '—'}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-[var(--muted)]">Email</dt>
              <dd className="font-mono text-xs text-[var(--ink)]">{acc.email ?? user?.email ?? '—'}</dd>
            </div>
            <div className="flex justify-between">
              <dt className="text-[var(--muted)]">Two-step verification</dt>
              <dd>
                <StatusBadge
                  status={acc.second_step || acc.two_factor_enabled ? 'enabled' : 'disabled'}
                  tone={acc.second_step || acc.two_factor_enabled ? 'ok' : 'warn'}
                />
              </dd>
            </div>
          </dl>
        </Panel>

        <Panel title="Change password">
          <form
            className="space-y-3"
            onSubmit={async (e) => {
              e.preventDefault();
              try {
                await api.post('/api/auth/password', { current: currentPw, new: newPw });
                toast.success('Password changed. Please sign in again.');
                await signOut();
              } catch (err) {
                toast.error(err instanceof Error ? err.message : 'Could not change password');
              }
            }}
          >
            <input
              type="password"
              required
              value={currentPw}
              onChange={(e) => setCurrentPw(e.target.value)}
              placeholder="Current password"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm"
            />
            <input
              type="password"
              required
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              placeholder="New password (12+ characters)"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm"
            />
            <Button type="submit" variant="primary" size="sm" icon={<ShieldCheck className="h-3.5 w-3.5" />}>
              Update password
            </Button>
          </form>
        </Panel>
      </div>

      <Panel
        title="Active sessions"
        actions={
          sessions.length > 1 ? (
            <Button
              size="sm"
              variant="secondary"
              icon={<LogOut className="h-3.5 w-3.5" />}
              onClick={async () => {
                try {
                  await api.del('/api/auth/sessions');
                  toast.success('Signed out other sessions');
                  void qc.invalidateQueries({ queryKey: ['my-account'] });
                } catch (err) {
                  toast.error(err instanceof Error ? err.message : 'Failed to sign out other devices');
                }
              }}
            >
              Sign out other devices
            </Button>
          ) : null
        }
      >
        {sessions.length === 0 ? (
          <p className="text-xs text-[var(--muted)]">No tracked sessions (local dev or API key mode).</p>
        ) : (
          <ul className="divide-y divide-[var(--border)] text-sm">
            {sessions.map((s: any) => (
              <li key={s.id} className="flex items-center justify-between py-2">
                <div>
                  <div className="font-medium">{s.device ?? s.user_agent ?? 'Browser session'}</div>
                  <div className="text-xs text-[var(--muted)]">{formatDateTime(s.created_at)}</div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    try {
                      await api.del(`/api/auth/sessions/${s.id}`);
                      toast.success('Session ended');
                      void qc.invalidateQueries({ queryKey: ['my-account'] });
                    } catch (err) {
                      toast.error(err instanceof Error ? err.message : 'Failed to revoke session');
                    }
                  }}
                >
                  Revoke
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
