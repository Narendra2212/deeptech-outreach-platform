import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { CheckCircle2, KeyRound, MailCheck, ShieldCheck, UserPlus } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { api, clearSession, setApiKey, setToken } from '@/lib/api';
import { useAuth } from '@/lib/auth';

type Mode = 'signin' | 'code' | 'forgot' | 'signup' | 'join' | 'reset' | 'confirm' | 'message';

interface InvitationMeta {
  email?: string;
  full_name?: string;
  roles?: string[];
  invited_by?: string;
}

function parseDeepLink(pathname: string): { mode: 'join' | 'reset' | 'confirm'; token: string } | null {
  const clean = pathname.replace(/^\/+/, '');
  const parts = clean.split('/');
  if (parts.length >= 2 && (parts[0] === 'join' || parts[0] === 'reset' || parts[0] === 'confirm')) {
    const token = decodeURIComponent(parts.slice(1).join('/')).trim();
    if (token) return { mode: parts[0], token };
  }
  return null;
}

function safeNextPath(search: string): string | null {
  const params = new URLSearchParams(search);
  const raw = (params.get('next') || '').trim();
  if (!raw || !raw.startsWith('/') || raw.startsWith('//')) return null;
  return raw;
}

export function LoginGate() {
  const { refresh } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const deepLink = useMemo(() => parseDeepLink(location.pathname), [location.pathname]);
  const nextTarget = useMemo(() => safeNextPath(location.search), [location.search]);

  const [mode, setMode] = useState<Mode>(deepLink?.mode ?? 'signin');
  const [linkToken, setLinkToken] = useState<string>(deepLink?.token ?? '');
  const [inviteMeta, setInviteMeta] = useState<InvitationMeta | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [password2, setPassword2] = useState('');
  const [fullName, setFullName] = useState('');
  const [note, setNote] = useState('');
  const [apiKeyVal, setApiKeyVal] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [ticket, setTicket] = useState('');
  const [code, setCode] = useState('');
  const [canSignUp, setCanSignUp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<{ title: string; body: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (deepLink) {
      setMode(deepLink.mode);
      setLinkToken(deepLink.token);
      setError(null);
    }
  }, [deepLink]);

  useEffect(() => {
    if (mode !== 'join' || !linkToken) return;
    setBusy(true);
    api
      .post<InvitationMeta>('/api/auth/invitation', { token: linkToken })
      .then((meta) => {
        setInviteMeta(meta);
        if (meta.email) setEmail(meta.email);
        if (meta.full_name) setFullName(meta.full_name);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : 'This invitation link is invalid or expired.');
      })
      .finally(() => setBusy(false));
  }, [mode, linkToken]);

  useEffect(() => {
    api
      .get<{ sign_up?: boolean; first_run?: boolean }>('/api/auth/options')
      .then((opts) => {
        setCanSignUp(Boolean(opts?.sign_up));
        if (opts?.first_run) setShowKey(true);
      })
      .catch(() => {});
  }, []);

  const afterSignedIn = async () => {
    await refresh();
    if (nextTarget) {
      if (nextTarget.startsWith('/admin') || nextTarget.startsWith('/approvals') || nextTarget.startsWith('/industry-news')) {
        try {
          await api.post('/api/marketing/studio/open', {});
          window.location.assign(nextTarget);
          return;
        } catch {
          // Fall back to standard SPA navigation if studio open fails
        }
      }
      navigate(nextTarget.replace(/^\/app/, '') || '/overview', { replace: true });
    }
  };

  const handleSignIn = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    clearSession();
    try {
      if (email.trim()) {
        const reply = await api.post<{ token?: string; needs_code?: boolean; ticket?: string }>(
          '/api/auth/login',
          { email: email.trim(), password },
        );
        setPassword('');
        if (reply.needs_code && reply.ticket) {
          setTicket(reply.ticket);
          setMode('code');
        } else if (reply.token) {
          setToken(reply.token);
          await afterSignedIn();
        }
      } else if (apiKeyVal.trim()) {
        setApiKey(apiKeyVal.trim());
        setApiKeyVal('');
        await afterSignedIn();
      } else {
        setError('Enter your email and password, or provide an API key.');
      }
    } catch (err) {
      clearSession();
      setError(err instanceof Error ? err.message : 'Sign-in failed');
    } finally {
      setBusy(false);
    }
  };

  const handleCode = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const reply = await api.post<{ token: string }>('/api/auth/login/code', { ticket, code: code.trim() });
      setToken(reply.token);
      await afterSignedIn();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Invalid code');
    } finally {
      setBusy(false);
    }
  };

  const handleForgot = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const reply = await api.post<{ message?: string }>('/api/auth/forgot', { email: email.trim() });
      setInfoMsg({ title: 'Reset link sent', body: reply.message ?? 'Check your inbox for a password reset link.' });
      setMode('message');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send reset link');
    } finally {
      setBusy(false);
    }
  };

  const handleSignUp = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password !== password2) {
      setError('The two passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const reply = await api.post<{ message?: string }>('/api/auth/sign-up', {
        full_name: fullName.trim(),
        email: email.trim(),
        password,
        ...(note.trim() ? { note: note.trim() } : {}),
      });
      setInfoMsg({ title: 'Request received', body: reply.message ?? 'Check your email to confirm your address.' });
      setMode('message');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not request account');
    } finally {
      setBusy(false);
    }
  };

  const handleJoin = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password !== password2) {
      setError('The two passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const reply = await api.post<{ message?: string }>('/api/auth/join', {
        token: linkToken,
        password,
        ...(fullName.trim() ? { full_name: fullName.trim() } : {}),
      });
      setPassword('');
      setPassword2('');
      setInfoMsg({
        title: 'Account activated',
        body: reply.message ?? 'Your account is ready. Sign in with your new password.',
      });
      navigate('/overview', { replace: true });
      setMode('message');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not activate invitation');
    } finally {
      setBusy(false);
    }
  };

  const handleReset = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (password !== password2) {
      setError('The two passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      await api.post('/api/auth/reset', { token: linkToken, password });
      setPassword('');
      setPassword2('');
      setInfoMsg({
        title: 'Password updated',
        body: 'Your password has been changed. Sign in with your new password.',
      });
      navigate('/overview', { replace: true });
      setMode('message');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reset link is invalid or expired');
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const reply = await api.post<{ message?: string }>('/api/auth/confirm', {
        token: linkToken,
        password,
      });
      setPassword('');
      setInfoMsg({
        title: 'Address confirmed',
        body: reply.message ?? 'Thank you. An administrator will review your account request.',
      });
      navigate('/overview', { replace: true });
      setMode('message');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not confirm email address');
    } finally {
      setBusy(false);
    }
  };

  const backToSignIn = () => {
    setError(null);
    setPassword('');
    setPassword2('');
    if (deepLink) navigate('/overview', { replace: true });
    setMode('signin');
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-[var(--canvas)] px-4 py-12">
      <div className="w-full max-w-sm rounded-xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-[var(--shadow-md)]">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-[var(--accent)] text-sm font-semibold text-white">
            AD
          </div>
          <div>
            <h1 className="text-base font-semibold tracking-[-0.02em] text-[var(--ink)]">Aerora Dynamics</h1>
            <p className="text-xs text-[var(--muted)]">Company &amp; Outreach Platform</p>
          </div>
        </div>

        {error ? (
          <div role="alert" className="mb-4 rounded-md border border-[var(--bad-border)] bg-[var(--bad-bg)] px-3 py-2 text-xs text-[var(--bad-ink)]">
            {error}
          </div>
        ) : null}

        {mode === 'signin' ? (
          <form onSubmit={handleSignIn} className="space-y-4">
            <div>
              <label htmlFor="login-email" className="mb-1 block text-xs font-medium text-[var(--ink)]">
                Email
              </label>
              <input
                id="login-email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@aeroradynamics.in"
                className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
              />
            </div>
            <div>
              <label htmlFor="login-password" className="mb-1 block text-xs font-medium text-[var(--ink)]">
                Password
              </label>
              <input
                id="login-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
              />
            </div>

            <div className="rounded-md border border-[var(--border)] bg-[var(--canvas)] p-3">
              <button
                type="button"
                onClick={() => setShowKey((s) => !s)}
                className="flex w-full items-center gap-2 text-xs font-medium text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <KeyRound className="h-3.5 w-3.5" />
                <span>Use shared API key instead</span>
              </button>
              {showKey ? (
                <div className="mt-2.5 space-y-1.5">
                  <input
                    type="password"
                    autoComplete="off"
                    value={apiKeyVal}
                    onChange={(e) => setApiKeyVal(e.target.value)}
                    placeholder="Shared API key"
                    className="h-8 w-full rounded-md border border-[var(--border-strong)] bg-[var(--surface)] px-2.5 text-xs font-mono text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
                  />
                  <p className="text-[11px] text-[var(--subtle)]">
                    For first-run setup. Cannot approve drafts or payments.
                  </p>
                </div>
              ) : null}
            </div>

            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Sign in
            </Button>

            <div className="flex items-center justify-between pt-1 text-xs">
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setMode('forgot');
                }}
                className="text-[var(--muted)] hover:text-[var(--accent-ink)] cursor-pointer"
              >
                Forgot password?
              </button>
              {canSignUp ? (
                <button
                  type="button"
                  onClick={() => {
                    setError(null);
                    setMode('signup');
                  }}
                  className="text-[var(--accent-ink)] hover:underline cursor-pointer"
                >
                  Ask for an account
                </button>
              ) : null}
            </div>
          </form>
        ) : null}

        {mode === 'code' ? (
          <form onSubmit={handleCode} className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-medium text-[var(--ink)]">
              <ShieldCheck className="h-4 w-4 text-[var(--accent)]" />
              <span>Two-step verification</span>
            </div>
            <p className="text-xs text-[var(--muted)]">
              Enter the code from your authenticator app or a recovery code.
            </p>
            <input
              type="text"
              autoComplete="one-time-code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="123456"
              className="h-10 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-center font-mono text-base tracking-widest text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Continue
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'forgot' ? (
          <form onSubmit={handleForgot} className="space-y-4">
            <p className="text-xs text-[var(--muted)]">Enter your email and we will send a password reset link.</p>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@aeroradynamics.in"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)] focus:border-[var(--accent)] focus:outline-none"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Send reset link
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'signup' ? (
          <form onSubmit={handleSignUp} className="space-y-3">
            <input
              required
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Full name"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="Work email"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Password (12+ characters)"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="password"
              required
              value={password2}
              onChange={(e) => setPassword2(e.target.value)}
              placeholder="Confirm password"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="What you need access for (optional)"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Request account
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'join' ? (
          <form onSubmit={handleJoin} className="space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
              <UserPlus className="h-4 w-4 text-[var(--accent)]" />
              <span>Accept your invitation</span>
            </div>
            {inviteMeta?.email ? (
              <div className="rounded-md border border-[var(--border)] bg-[var(--canvas)] px-3 py-2 text-xs text-[var(--muted)]">
                <div>
                  Account: <span className="font-mono text-[var(--ink)]">{inviteMeta.email}</span>
                </div>
                {inviteMeta.roles && inviteMeta.roles.length > 0 ? (
                  <div className="mt-0.5">Roles: {inviteMeta.roles.join(', ')}</div>
                ) : null}
              </div>
            ) : null}
            <input
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              placeholder="Full name"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="password"
              required
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Choose a password (12+ characters)"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="password"
              required
              autoComplete="new-password"
              value={password2}
              onChange={(e) => setPassword2(e.target.value)}
              placeholder="Confirm password"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Activate account
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'reset' ? (
          <form onSubmit={handleReset} className="space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
              <KeyRound className="h-4 w-4 text-[var(--accent)]" />
              <span>Set a new password</span>
            </div>
            <input
              type="password"
              required
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="New password (12+ characters)"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <input
              type="password"
              required
              autoComplete="new-password"
              value={password2}
              onChange={(e) => setPassword2(e.target.value)}
              placeholder="Confirm new password"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Update password
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'confirm' ? (
          <form onSubmit={handleConfirm} className="space-y-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
              <MailCheck className="h-4 w-4 text-[var(--accent)]" />
              <span>Confirm your email address</span>
            </div>
            <p className="text-xs text-[var(--muted)]">
              Re-enter the password you chose during sign-up to confirm your address.
            </p>
            <input
              type="password"
              required
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Your sign-up password"
              className="h-9 w-full rounded-md border border-[var(--border-strong)] bg-[var(--canvas)] px-3 text-sm text-[var(--ink)]"
            />
            <Button type="submit" variant="primary" loading={busy} className="w-full">
              Confirm address
            </Button>
            <button
              type="button"
              onClick={backToSignIn}
              className="w-full text-center text-xs text-[var(--muted)] hover:text-[var(--ink)] cursor-pointer"
            >
              Back to sign in
            </button>
          </form>
        ) : null}

        {mode === 'message' && infoMsg ? (
          <div className="space-y-4">
            <div className="flex items-center gap-2 text-sm font-semibold text-[var(--ink)]">
              <CheckCircle2 className="h-4 w-4 text-emerald-500" />
              <h2>{infoMsg.title}</h2>
            </div>
            <p className="text-xs text-[var(--muted)]">{infoMsg.body}</p>
            <Button variant="secondary" className="w-full" onClick={backToSignIn}>
              Back to sign in
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
