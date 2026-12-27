import { useEffect, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import {
  HelpCircle,
  LogOut,
  Menu,
  Moon,
  Search,
  Sparkles,
  Sun,
  User,
  X,
} from 'lucide-react';
import { api } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { cn, isEditableTarget } from '@/lib/cn';
import { PRIMARY_NAV } from '@/lib/navigation';
import { JELLY_PALETTES, useTheme } from '@/lib/theme';
import { CommandPalette } from './CommandPalette';
import { ShortcutsModal } from './ShortcutsModal';

/**
 * Postiz-inspired framed dual-surface shell fused with our Jelly Companion 5-theme palettes.
 * Left: 80px floating rounded icon-rail with centered icon+label pills.
 * Right: Floating rounded workspace panel divided by crisp 1px architectural hairlines.
 */
export function AppShell({ children }: { children: ReactNode }) {
  const { user, readiness, signOut, hasAnyPerm } = useAuth();
  const { theme, palette, toggle, setPalette } = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();

  // Lightweight live count for pending approvals badge on "Work"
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
  const activeLlm = readiness?.active_llm;

  const isNavActive = (prefixes: string[]) =>
    prefixes.some((p) => location.pathname === p || location.pathname.startsWith(`${p}/`));

  const workspaceItems = PRIMARY_NAV.filter((i) => i.group === 'workspace' && hasAnyPerm(i.needs));
  const systemItems = PRIMARY_NAV.filter((i) => i.group === 'system' && hasAnyPerm(i.needs));
  const activeHub =
    PRIMARY_NAV.find((item) => isNavActive(item.matchPrefixes)) ?? PRIMARY_NAV[0];

  const renderRailItem = (item: (typeof PRIMARY_NAV)[number]) => {
    const Icon = item.icon;
    const active = isNavActive(item.matchPrefixes);
    const badge = item.id === 'work' && pendingApprovals > 0 ? pendingApprovals : null;

    return (
      <button
        key={item.id}
        type="button"
        onClick={() => navigate(item.path)}
        title={item.label}
        className={cn(
          'group relative flex w-[64px] h-[54px] flex-col items-center justify-center gap-[4px] rounded-[12px] px-1 font-semibold transition-colors duration-150 active:scale-[0.96] cursor-pointer',
          active
            ? 'bg-[var(--box-focused)] text-[var(--text-focused)] shadow-[var(--shadow-sm)]'
            : 'text-[var(--text-blur)] hover:bg-[var(--box-hover)] hover:text-[var(--ink)]',
        )}
      >
        <Icon className="h-[19px] w-[19px] shrink-0 stroke-[1.8]" />
        <span className="w-full shrink-0 truncate text-center text-[10px] leading-[1.1] tracking-[-0.01em]">
          {item.shortLabel}
        </span>
        {badge !== null ? (
          <span className="absolute right-1.5 top-1.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-[var(--accent)] px-1 text-[9px] font-bold tabular-nums text-white">
            {badge > 9 ? '9+' : badge}
          </span>
        ) : null}
      </button>
    );
  };

  const railContent = (
    <div className="flex h-full w-[80px] flex-col items-center justify-between rounded-[12px] bg-[var(--surface-inner)] py-3.5 border border-[var(--line-color)]/60">
      {/* Top: Brand + Primary Navigation */}
      <div className="flex flex-col items-center gap-5 w-full overflow-y-auto px-2">
        <button
          type="button"
          onClick={() => navigate('/overview')}
          title="Aerora Dynamics — Command Center"
          className="flex h-[42px] w-[42px] shrink-0 items-center justify-center rounded-[12px] bg-[var(--accent)] text-sm font-bold tracking-tight text-white shadow-[var(--shadow-sm)] transition-transform duration-150 hover:scale-[1.03] active:scale-[0.96] cursor-pointer"
        >
          AD
        </button>

        <nav className="flex flex-col items-center gap-1.5 w-full" aria-label="Main navigation">
          {workspaceItems.map(renderRailItem)}

          {systemItems.length > 0 ? (
            <>
              <div className="my-1.5 h-[1px] w-8 bg-[var(--block-sep)]" />
              {systemItems.map(renderRailItem)}
            </>
          ) : null}
        </nav>
      </div>

      {/* Bottom: Account & Sign Out */}
      <div className="flex flex-col items-center gap-1.5 pt-2 border-t border-[var(--block-sep)] w-[56px]">
        <button
          type="button"
          onClick={() => navigate('/system/account')}
          title={user?.full_name ?? user?.name ?? 'Account'}
          aria-label="Account"
          className="flex h-9 w-9 items-center justify-center rounded-[10px] text-[var(--text-blur)] hover:bg-[var(--box-hover)] hover:text-[var(--ink)] transition-colors cursor-pointer"
        >
          <User className="h-[17px] w-[17px]" />
        </button>
        <button
          type="button"
          onClick={() => void signOut()}
          title="Sign out"
          aria-label="Sign out"
          className="flex h-9 w-9 items-center justify-center rounded-[10px] text-[var(--text-blur)] hover:bg-[var(--bad-bg)] hover:text-[var(--bad-ink)] transition-colors cursor-pointer"
        >
          <LogOut className="h-[17px] w-[17px]" />
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-full w-full overflow-hidden bg-[var(--shell-bg)] p-[12px] max-lg:p-[8px] gap-[8px]">
      {/* Desktop Slim Postiz Icon Rail */}
      <aside className="hidden lg:flex shrink-0 h-full">{railContent}</aside>

      {/* Mobile Slide-Over Rail */}
      {mobileOpen ? (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/55 backdrop-blur-[2px]"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 p-2 flex items-start gap-2">
            {railContent}
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              aria-label="Close menu"
              className="mt-2 flex h-9 w-9 items-center justify-center rounded-[10px] bg-[var(--surface-inner)] text-[var(--ink)] shadow-md cursor-pointer"
            >
              <X className="h-4 w-4" />
            </button>
          </aside>
        </div>
      ) : null}

      {/* Right Framed Main Workspace Panel — Postiz 1px structural hairline grid */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-[12px] bg-[var(--line-color)] gap-[1px] border border-[var(--line-color)]/80">
        {/* Top Workspace Header (72px) */}
        <header className="relative flex h-[72px] max-lg:h-[60px] shrink-0 items-center justify-between gap-4 bg-[var(--surface-inner)] px-5 max-lg:px-3">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="lg:hidden flex h-9 w-9 items-center justify-center rounded-[10px] text-[var(--text-blur)] hover:bg-[var(--box-hover)] hover:text-[var(--ink)] cursor-pointer"
            >
              <Menu className="h-5 w-5" />
            </button>
            <div className="min-w-0">
              <div className="truncate text-[21px] max-lg:text-[18px] font-semibold tracking-[-0.02em] text-[var(--ink)] leading-tight">
                {activeHub.label}
              </div>
            </div>
          </div>

          {/* Right Utility Strip separated by Postiz 1px x 20px hairlines */}
          <div className="flex items-center gap-3.5 max-lg:gap-2 shrink-0 text-[var(--text-blur)]">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="flex h-9 items-center gap-2.5 rounded-[10px] bg-[var(--btn-simple)] px-3 text-xs font-medium text-[var(--muted)] hover:text-[var(--ink)] hover:bg-[var(--box-hover)] transition-colors cursor-pointer"
            >
              <Search className="h-3.5 w-3.5 shrink-0" />
              <span className="hidden xl:inline">Quick jump…</span>
              <kbd className="hidden sm:inline rounded bg-[var(--surface-inner)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--subtle)] border border-[var(--line-color)]">
                Ctrl K
              </kbd>
            </button>

            <div className="hidden md:block w-[1px] h-[20px] bg-[var(--block-sep)]" />

            {/* Active LLM Pill (Gemini Free Tier / OpenAI / Local) */}
            <button
              type="button"
              onClick={() => navigate('/system/settings')}
              title="Configure Gemini (free tier) or OpenAI API key"
              className={cn(
                'hidden sm:inline-flex h-8 items-center gap-1.5 rounded-[10px] px-2.5 text-xs font-semibold transition-colors cursor-pointer',
                activeLlm?.provider === 'gemini' || activeLlm?.provider === 'openai'
                  ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                  : 'bg-[var(--btn-simple)] text-[var(--muted)] hover:text-[var(--ink)]',
              )}
            >
              <Sparkles className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate max-w-[140px]">
                {activeLlm?.provider === 'gemini'
                  ? `Gemini · ${activeLlm.model}`
                  : activeLlm?.provider === 'openai'
                    ? `OpenAI · ${activeLlm.model}`
                    : 'Add Free Gemini Key'}
              </span>
            </button>

            <div className="hidden md:block w-[1px] h-[20px] bg-[var(--block-sep)]" />

            {/* Jelly 5-Theme Palette Swatches */}
            <div
              className="hidden md:flex items-center gap-1.5 rounded-[10px] bg-[var(--btn-simple)] px-2.5 h-8"
              aria-label="Jelly theme palette"
            >
              {JELLY_PALETTES.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  title={`${p.label} palette`}
                  onClick={() => setPalette(p.id)}
                  className={cn(
                    'h-3.5 w-3.5 rounded-full border transition-transform duration-150 active:scale-90 cursor-pointer',
                    palette === p.id
                      ? 'scale-115 ring-2 ring-[var(--accent)] ring-offset-1 ring-offset-[var(--btn-simple)] border-white/60'
                      : 'border-black/15 opacity-75 hover:opacity-100',
                  )}
                  style={{ background: p.swatch }}
                />
              ))}
            </div>

            {/* Mode Toggle */}
            <button
              type="button"
              onClick={toggle}
              title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
              aria-label="Toggle light or dark mode"
              className="flex h-8 w-8 items-center justify-center rounded-[10px] hover:bg-[var(--box-hover)] hover:text-[var(--ink)] transition-colors cursor-pointer"
            >
              {theme === 'dark' ? <Sun className="h-[17px] w-[17px]" /> : <Moon className="h-[17px] w-[17px]" />}
            </button>

            {/* Shortcuts */}
            <button
              type="button"
              onClick={() => setShortcutsOpen(true)}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
              className="hidden sm:flex h-8 w-8 items-center justify-center rounded-[10px] hover:bg-[var(--box-hover)] hover:text-[var(--ink)] transition-colors cursor-pointer"
            >
              <HelpCircle className="h-[17px] w-[17px]" />
            </button>

            {features.length > 0 ? (
              <>
                <div className="hidden lg:block w-[1px] h-[20px] bg-[var(--block-sep)]" />
                <button
                  type="button"
                  onClick={() => navigate('/system/settings')}
                  className={cn(
                    'hidden lg:inline-flex h-8 items-center gap-1.5 rounded-[10px] border px-2.5 text-xs font-semibold tabular-nums cursor-pointer transition-opacity hover:opacity-90',
                    allReady
                      ? 'border-[var(--ok-border)] bg-[var(--ok-bg)] text-[var(--ok-ink)]'
                      : 'border-[var(--warn-border)] bg-[var(--warn-bg)] text-[var(--warn-ink)]',
                  )}
                >
                  {readyCount}/{features.length} live
                </button>
              </>
            ) : null}
          </div>
        </header>

        {/* Main Workspace Canvas */}
        <main className="flex-1 min-h-0 overflow-y-auto bg-[var(--surface-inner)]">
          <div className="mx-auto max-w-[1440px] px-6 py-5 max-lg:px-4">{children}</div>
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      <ShortcutsModal open={shortcutsOpen} onClose={() => setShortcutsOpen(false)} />
    </div>
  );
}
