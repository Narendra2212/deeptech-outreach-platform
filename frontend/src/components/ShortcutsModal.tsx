import { useEffect } from 'react';
import { X } from 'lucide-react';

const SHORTCUTS = [
  { keys: 'Ctrl + K', desc: 'Open command palette (workspaces & live search)' },
  { keys: '/', desc: 'Focus table filter on the current screen' },
  { keys: '?', desc: 'Show or hide keyboard shortcuts' },
  { keys: 'Esc', desc: 'Close active drawer or palette' },
];

export function ShortcutsModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center px-4" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts">
      <div className="fixed inset-0 bg-slate-950/45" onClick={onClose} />
      <div className="relative z-10 w-full max-w-md rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-5 shadow-[var(--shadow-lg)]">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[var(--ink)]">Keyboard shortcuts</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-subtle)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="divide-y divide-[var(--border)]">
          {SHORTCUTS.map((s) => (
            <div key={s.keys} className="flex items-center justify-between py-2.5 text-sm">
              <span className="text-[var(--muted)]">{s.desc}</span>
              <kbd className="rounded border border-[var(--border-strong)] bg-[var(--surface-subtle)] px-2 py-0.5 text-xs text-[var(--ink)]">
                {s.keys}
              </kbd>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
