import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

interface PageHeaderProps {
  title: string;
  description?: string;
  actions?: ReactNode;
  tabs?: { id: string; label: string; count?: number }[];
  activeTab?: string;
  onTabChange?: (id: string) => void;
}

export function PageHeader({
  title,
  description,
  actions,
  tabs,
  activeTab,
  onTabChange,
}: PageHeaderProps) {
  return (
    <div className="mb-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-xl font-bold tracking-[-0.02em] text-[var(--ink)]">{title}</h1>
          {description ? (
            <p className="mt-1 max-w-2xl text-sm text-[var(--muted)]">{description}</p>
          ) : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div> : null}
      </div>

      {tabs && tabs.length > 0 && onTabChange ? (
        <div
          role="tablist"
          className="mt-4 inline-flex items-center gap-1 overflow-x-auto rounded-[12px] bg-[var(--btn-simple)] p-1"
        >
          {tabs.map((tab) => {
            const active = tab.id === activeTab;
            return (
              <button
                key={tab.id}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => onTabChange(tab.id)}
                className={cn(
                  'flex items-center gap-1.5 whitespace-nowrap rounded-[9px] px-3 py-1.5 text-xs font-semibold transition-all duration-150 active:scale-[0.97] cursor-pointer',
                  active
                    ? 'bg-[var(--surface-inner)] text-[var(--ink)] shadow-[var(--shadow-sm)]'
                    : 'text-[var(--text-blur)] hover:text-[var(--ink)]',
                )}
              >
                <span>{tab.label}</span>
                {tab.count !== undefined ? (
                  <span
                    className={cn(
                      'rounded-full px-1.5 py-0.2 text-[11px] tabular-nums',
                      active
                        ? 'bg-[var(--accent-soft)] text-[var(--accent-ink)]'
                        : 'bg-[var(--surface-inner)]/70 text-[var(--subtle)]',
                    )}
                  >
                    {tab.count}
                  </span>
                ) : null}
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

interface StatStripProps {
  items: { label: string; value: string | number; hint?: string; tone?: 'ok' | 'warn' | 'bad' | 'neutral' }[];
}

export function StatStrip({ items }: StatStripProps) {
  return (
    <div className="mb-6 grid grid-cols-2 gap-3 sm:grid-cols-4">
      {items.map((item) => (
        <div
          key={item.label}
          className="rounded-[12px] border border-[var(--line-color)] bg-[var(--table-header)] px-4 py-3.5 transition-colors hover:bg-[var(--box-hover)]"
        >
          <div className="text-xs font-medium text-[var(--muted)]">{item.label}</div>
          <div
            className={cn(
              'mt-1 text-xl font-bold tabular-nums tracking-[-0.02em]',
              item.tone === 'ok'
                ? 'text-[var(--ok-ink)]'
                : item.tone === 'warn'
                  ? 'text-[var(--warn-ink)]'
                  : item.tone === 'bad'
                    ? 'text-[var(--bad-ink)]'
                    : 'text-[var(--ink)]',
            )}
          >
            {item.value}
          </div>
          {item.hint ? <div className="mt-0.5 text-xs text-[var(--subtle)]">{item.hint}</div> : null}
        </div>
      ))}
    </div>
  );
}

interface PanelProps {
  title?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  noPadding?: boolean;
}

export function Panel({ title, description, actions, children, className, noPadding }: PanelProps) {
  return (
    <section
      className={cn(
        'overflow-hidden rounded-[12px] border border-[var(--line-color)] bg-[var(--surface-inner)]',
        className,
      )}
    >
      {title || actions ? (
        <div className="flex items-center justify-between gap-3 border-b border-[var(--line-color)] bg-[var(--table-header)] px-5 py-3.5">
          <div className="min-w-0">
            {title ? <h2 className="text-sm font-semibold text-[var(--ink)]">{title}</h2> : null}
            {description ? <p className="text-xs text-[var(--muted)]">{description}</p> : null}
          </div>
          {actions ? <div className="flex items-center gap-2 shrink-0">{actions}</div> : null}
        </div>
      ) : null}
      <div className={noPadding ? '' : 'p-5'}>{children}</div>
    </section>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-[12px] border border-dashed border-[var(--border-strong)] bg-[var(--table-header)] px-6 py-10 text-center">
      <p className="text-sm font-semibold text-[var(--ink)]">{title}</p>
      {description ? <p className="mt-1 max-w-md text-xs text-[var(--muted)]">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

export function ErrorBanner({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div
      role="alert"
      className="flex items-center justify-between gap-3 rounded-2xl border border-[var(--bad-border)] bg-[var(--bad-bg)] px-4 py-3 text-sm text-[var(--bad-ink)]"
    >
      <span>{message}</span>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="rounded-lg border border-[var(--bad-border)] px-2.5 py-1 text-xs font-semibold hover:opacity-80 cursor-pointer"
        >
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function TableSkeleton({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="glass-panel overflow-hidden rounded-[20px]">
      <div className="border-b border-[var(--border)] bg-[var(--surface-subtle)] px-4 py-3 flex gap-4">
        {Array.from({ length: cols }).map((_, i) => (
          <div key={i} className="skeleton h-3.5 w-24" />
        ))}
      </div>
      <div className="divide-y divide-[var(--border)]">
        {Array.from({ length: rows }).map((_, r) => (
          <div key={r} className="flex items-center gap-4 px-4 py-3.5">
            {Array.from({ length: cols }).map((_, c) => (
              <div
                key={c}
                className="skeleton h-4"
                style={{ width: c === 0 ? '28%' : `${Math.max(12, 22 - c * 2)}%` }}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
