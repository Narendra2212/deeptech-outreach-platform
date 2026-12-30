import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Search } from 'lucide-react';
import { api } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { ALL_JUMP_TARGETS, resolveBackendLink } from '@/lib/navigation';

interface SearchResult {
  type?: string;
  kind?: string;
  id?: string | number;
  title?: string;
  label?: string;
  subtitle?: string;
  route?: string;
  link?: string;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
}

function resolveResultPath(item: SearchResult): string {
  if (item.route || item.link) return resolveBackendLink(item.route ?? item.link);
  const kind = (item.type ?? item.kind ?? '').toLowerCase();
  const map: Record<string, string> = {
    account: '/growth/sales',
    company: '/growth/sales',
    lead: '/growth/sales',
    deal: '/growth/sales',
    investor: '/capital/fundraising',
    grant: '/capital/grants',
    campaign: '/growth/campaigns',
    task: '/work/tasks',
    project: '/work/projects',
    document: '/system/documents',
    meeting: '/work/meetings',
  };
  return map[kind] ?? '/overview';
}

export function CommandPalette({ open, onClose }: CommandPaletteProps) {
  const [query, setQuery] = useState('');
  const [remote, setRemote] = useState<SearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const { hasAnyPerm } = useAuth();

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setRemote([]);
    setCursor(0);
    setTimeout(() => inputRef.current?.focus(), 10);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const q = query.trim();
    if (q.length < 2) {
      setRemote([]);
      return;
    }
    const timer = setTimeout(async () => {
      setSearching(true);
      try {
        const res = await api.get<{ items?: SearchResult[]; results?: SearchResult[] } | SearchResult[]>(
          '/api/search',
          { q },
        );
        const list = Array.isArray(res) ? res : (res?.items ?? res?.results ?? []);
        setRemote(list.slice(0, 8));
      } catch {
        setRemote([]);
      } finally {
        setSearching(false);
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [open, query]);

  const navMatches = useMemo(() => {
    const allowed = ALL_JUMP_TARGETS.filter((item) => hasAnyPerm(item.needs));
    const q = query.trim().toLowerCase();
    if (!q) return allowed.slice(0, 10);
    return allowed.filter(
      (item) =>
        item.label.toLowerCase().includes(q) ||
        item.group.toLowerCase().includes(q) ||
        item.id.toLowerCase().includes(q) ||
        item.keywords.some((k) => k.includes(q)),
    );
  }, [query, hasAnyPerm]);

  const entries = useMemo(() => {
    const items: { key: string; label: string; meta: string; path: string }[] = [];
    for (const item of navMatches) {
      items.push({ key: `nav-${item.id}`, label: item.label, meta: item.group, path: item.path });
    }
    for (const [idx, r] of remote.entries()) {
      const kind = r.type ?? r.kind ?? 'record';
      const label = r.title ?? r.label ?? 'Untitled';
      items.push({
        key: `res-${kind}-${r.id ?? idx}`,
        label,
        meta: r.subtitle ? `${kind} · ${r.subtitle}` : kind,
        path: resolveResultPath(r),
      });
    }
    return items;
  }, [navMatches, remote]);

  useEffect(() => {
    setCursor(0);
  }, [entries.length]);

  if (!open) return null;

  const choose = (path: string) => {
    onClose();
    navigate(path);
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[14vh] px-4"
      role="dialog"
      aria-modal="true"
      aria-label="Command palette"
    >
      <div className="fixed inset-0 bg-slate-950/45 backdrop-blur-[1px]" onClick={onClose} />
      <div className="relative z-10 w-full max-w-lg overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] shadow-[var(--shadow-lg)]">
        <div className="flex items-center gap-2.5 border-b border-[var(--border)] px-3.5 py-2.5">
          <Search className="h-4 w-4 text-[var(--subtle)] shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault();
                onClose();
              } else if (e.key === 'ArrowDown') {
                e.preventDefault();
                setCursor((c) => Math.min(c + 1, Math.max(0, entries.length - 1)));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                setCursor((c) => Math.max(c - 1, 0));
              } else if (e.key === 'Enter' && entries[cursor]) {
                e.preventDefault();
                choose(entries[cursor].path);
              }
            }}
            placeholder="Jump anywhere or search records…"
            className="w-full bg-transparent text-sm text-[var(--ink)] placeholder:text-[var(--subtle)] focus:outline-none"
          />
          <kbd className="rounded border border-[var(--border)] bg-[var(--surface-subtle)] px-1.5 py-0.5 text-[11px] text-[var(--subtle)]">
            Esc
          </kbd>
        </div>

        <div className="max-h-80 overflow-y-auto py-1.5">
          {entries.length === 0 ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--muted)]">
              {searching ? 'Searching…' : 'No matching workspaces or records.'}
            </div>
          ) : (
            entries.map((entry, idx) => (
              <button
                key={entry.key}
                type="button"
                onMouseEnter={() => setCursor(idx)}
                onClick={() => choose(entry.path)}
                className={`flex w-full items-center justify-between px-3.5 py-2 text-left text-sm cursor-pointer ${
                  idx === cursor
                    ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                    : 'text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                }`}
              >
                <span className="truncate font-medium">{entry.label}</span>
                <span className="ml-3 flex items-center gap-1.5 text-xs text-[var(--subtle)] shrink-0">
                  <span>{entry.meta}</span>
                  <ArrowRight className="h-3 w-3" />
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
