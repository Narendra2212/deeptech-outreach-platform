import { useEffect, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  ChevronLeft,
  ChevronRight,
  HelpCircle,
  LogOut,
  Menu,
  Moon,
  Search,
  Sun,
  X,
} from 'lucide-react';
import { api } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { cn, isEditableTarget } from '@/lib/cn';
import { PRIMARY_NAV } from '@/lib/navigation';
import { JELLY_PALETTES, useTheme } from '@/lib/theme';
import { CommandPalette } from './CommandPalette';
import { ShortcutsModal } from './ShortcutsModal';

export function AppShell({ children }: { children: ReactNode }) {
  const { user, readiness, signOut, hasAnyPerm } = useAuth();
  const { theme, palette, toggle, setPalette } = useTheme();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();

  // Lightweight live count for pending approvals badge on "Work & Inbox"
  const approvalsQ = useQuery({
    queryKey: ['approvals'],
    queryFn: () => api.get<any>('/api/approvals').catch(() => []),
    staleTime: 30_000,
  });
  const pendingApprovals = (
    Array.isArray(approvalsQ.data) ? approvalsQ.data : (approvalsQ.data?.items ?? approvalsQ.data?.approvals ?? [])
  ).filter((a: any) => !a.state || a.state === 'pending' || a.state === 'under_review').length;

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if (e.key === '?' && !e.metaKey && !e.ctrlKey && !isEditableTarget(e.target)) {
        e.preventDefault();
        setShortcutsOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const features = readiness?.features ?? [];
  const readyCount = features.filter((f) => f.ready).length;
  const allReady = features.length > 0 && readyCount === features.length;

  const isNavActive = (prefixes: string[]) =>
    prefixes.some((p) => location.pathname === p || location.pathname.startsWith(`${p}/`));

  const workspaceItems = PRIMARY_NAV.filter((i) => i.group === 'workspace' && hasAnyPerm(i.needs));
  const systemItems = PRIMARY_NAV.filter((i) => i.group === 'system' && hasAnyPerm(i.needs));

  const renderNavItem = (item: (typeof PRIMARY_NAV)[number]) => {
    const Icon = item.icon;
    const active = isNavActive(item.matchPrefixes);
    const badge = item.id === 'work' && pendingApprovals > 0 ? pendingApprovals : null;

    return (
      <button
        key={item.id}
        type="button"
        onClick={() => navigate(item.path)}
        title={collapsed ? item.label : undefined}
        className={cn(
          'flex w-full items-center justify-between gap-2.5 rounded-lg px-2.5 py-2 text-[13px] font-medium transition-colors duration-100 cursor-pointer',
          collapsed && 'justify-center px-2',
          active
            ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
            : 'text-[var(--muted)] hover:bg-[var(--surface)] hover:text-[var(--ink)]',
        )}
      >
        <span className="flex items-center gap-2.5 min-w-0">
          <Icon className="h-4 w-4 shrink-0" />
          {!collapsed ? <span className="truncate">{item.label}</span> : null}
        </span>
        {!collapsed && badge !== null ? (
          <span className="rounded-full bg-[var(--warn-bg)] border border-[var(--warn-border)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--warn-ink)]">
            {badge}
          </span>
        ) : null}
      </button>
    );
  };

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[var(--sidebar)] backdrop-blur-xl border-r border-[var(--border)]">
      <div className="flex h-14 items-center justify-between border-b border-[var(--border)] px-3.5">
        {!collapsed ? (
          <button
            type="button"
            onClick={() => navigate('/overview')}
            className="flex items-center gap-2.5 text-left cursor-pointer"
          >
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-semibold text-white">
              AD
            </span>
            <div className="leading-tight">
              <div className="text-sm font-semibold text-[var(--ink)]">Aerora Dynamics</div>
              <div className="text-[11px] text-[var(--subtle)]">Operating System</div>
            </div>
          </button>
        ) : (
          <button
            type="button"
            onClick={() => navigate('/overview')}
            className="mx-auto flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent)] text-xs font-semibold text-white cursor-pointer"
          >
            AD
          </button>
        )}
        <button
          type="button"
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className="hidden lg:inline-flex rounded-md p-1 text-[var(--muted)] hover:bg-[var(--surface)] hover:text-[var(--ink)] cursor-pointer"
        >
          {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
        </button>
        <button
          type="button"
          onClick={() => setMobileOpen(false)}
          aria-label="Close navigation"
          className="lg:hidden rounded-md p-1 text-[var(--muted)] hover:bg-[var(--surface)] cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 py-4 space-y-6" aria-label="Main navigation">
        <div className="space-y-1">{workspaceItems.map(renderNavItem)}</div>

        {systemItems.length > 0 ? (
          <div className="space-y-1 border-t border-[var(--border)] pt-4">
            {!collapsed ? (
              <div className="mb-1.5 px-2.5 text-[11px] font-medium text-[var(--subtle)]">Platform</div>
            ) : null}
            {systemItems.map(renderNavItem)}
          </div>
        ) : null}
      </nav>

      <div className="border-t border-[var(--border)] p-2.5">
        {!collapsed ? (
          <div className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5">
            <button
              type="button"
              onClick={() => navigate('/system/account')}
              className="min-w-0 text-left cursor-pointer hover:opacity-80"
            >
              <div className="truncate text-xs font-medium text-[var(--ink)]">
                {user?.full_name ?? user?.name ?? 'Local operator'}
              </div>
              <div className="truncate text-[11px] text-[var(--subtle)]">
                {user?.role ?? (user?.verified ? 'Signed in' : 'Local dev')}
              </div>
            </button>
            <button
              type="button"
              onClick={() => void signOut()}
              title="Sign out"
              aria-label="Sign out"
              className="rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface)] hover:text-[var(--bad-ink)] cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => void signOut()}
            title="Sign out"
            className="mx-auto flex rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface)] cursor-pointer"
          >
            <LogOut className="h-4 w-4" />
          </button>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex h-full overflow-hidden">
      <aside className={cn('hidden lg:block shrink-0 transition-[width] duration-150', collapsed ? 'w-16' : 'w-56')}>
        {sidebarContent}
      </aside>

      {mobileOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-slate-950/45" onClick={() => setMobileOpen(false)} />
          <aside className="relative z-10 w-60 max-w-[85vw]">{sidebarContent}</aside>
        </div>
      ) : null}

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--surface)] backdrop-blur-xl px-4 lg:px-6">
          <div className="flex items-center gap-2.5 min-w-0 flex-1">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="lg:hidden rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface-subtle)] cursor-pointer"
            >
              <Menu className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="flex h-8 w-full max-w-md items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--canvas)] px-3 text-xs text-[var(--subtle)] hover:border-[var(--border-strong)] hover:text-[var(--ink)] cursor-pointer transition-colors"
            >
              <span className="flex items-center gap-2 truncate">
                <Search className="h-3.5 w-3.5 shrink-0" />
                <span>Jump anywhere or search accounts, deals, tasks…</span>
              </span>
              <kbd className="hidden sm:inline rounded border border-[var(--border)] bg-[var(--surface)] px-1.5 py-0.5 text-[10px]">
                Ctrl K
              </kbd>
            </button>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <div className="hidden md:flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-solid,var(--surface))] px-2 py-1" aria-label="Theme palette">
              {JELLY_PALETTES.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  title={`${p.label} theme`}
                  onClick={() => setPalette(p.id)}
                  className={cn(
                    'h-4 w-4 rounded-full border transition-transform duration-150 active:scale-90 cursor-pointer',
                    palette === p.id ? 'scale-110 ring-2 ring-[var(--accent)] ring-offset-1' : 'border-black/15 opacity-80 hover:opacity-100',
                  )}
                  style={{ background: p.swatch }}
                />
              ))}
            </div>
            {features.length > 0 ? (
              <button
                type="button"
                onClick={() => navigate('/system/settings')}
                className={cn(
                  'hidden sm:inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium tabular-nums cursor-pointer',
                  allReady
                    ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-ink)]'
                    : 'border-[var(--warn-border)] bg-[var(--warn-bg)] text-[var(--warn-ink)]',
                )}
              >
                {readyCount}/{features.length} integrations live
              </button>
            ) : null}

            <button
              type="button"
              onClick={() => setShortcutsOpen(true)}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
              className="rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)] cursor-pointer"
            >
              <HelpCircle className="h-4 w-4" />
            </button>

            <button
              type="button"
              onClick={toggle}
              title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
              aria-label="Toggle theme"
              className="rounded-md p-1.5 text-[var(--muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)] cursor-pointer"
            >
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">{children}</div>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <ShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </div>
  );
}
