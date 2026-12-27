import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, Search } from 'lucide-react';
import { cn, isEditableTarget } from '@/lib/cn';
import { EmptyState, TableSkeleton } from './PagePrimitives';

export interface Column<T = any> {
  key: string;
  header: string;
  align?: 'left' | 'right';
  sortable?: boolean;
  sortValue?: (row: T) => string | number;
  render: (row: T) => ReactNode;
  className?: string;
}

interface DataTableProps<T = any> {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T, index: number) => string | number;
  loading?: boolean;
  searchable?: boolean;
  searchPlaceholder?: string;
  searchText?: (row: T) => string;
  onRowClick?: (row: T) => void;
  emptyTitle?: string;
  emptyDescription?: string;
  emptyAction?: ReactNode;
  toolbar?: ReactNode;
}

export function DataTable<T = any>({
  rows,
  columns,
  rowKey,
  loading = false,
  searchable = true,
  searchPlaceholder = 'Filter rows… (press /)',
  searchText,
  onRowClick,
  emptyTitle = 'No records yet',
  emptyDescription,
  emptyAction,
  toolbar,
}: DataTableProps<T>) {
  const [query, setQuery] = useState('');
  const [sortCol, setSortCol] = useState<string | null>(null);
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc');
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!searchable) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === '/' && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditableTarget(e.target)) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [searchable]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    let list = rows;
    if (q) {
      list = rows.filter((row) => {
        const hay = searchText ? searchText(row) : JSON.stringify(row);
        return hay.toLowerCase().includes(q);
      });
    }
    if (sortCol) {
      const col = columns.find((c) => c.key === sortCol);
      if (col) {
        list = [...list].sort((a, b) => {
          const av = col.sortValue
            ? col.sortValue(a)
            : String((a as Record<string, unknown>)[col.key] ?? '');
          const bv = col.sortValue
            ? col.sortValue(b)
            : String((b as Record<string, unknown>)[col.key] ?? '');
          const cmp =
            typeof av === 'number' && typeof bv === 'number'
              ? av - bv
              : String(av).localeCompare(String(bv), undefined, { numeric: true });
          return sortDir === 'asc' ? cmp : -cmp;
        });
      }
    }
    return list;
  }, [rows, query, searchText, sortCol, sortDir, columns]);

  if (loading) return <TableSkeleton rows={6} cols={Math.min(columns.length, 6)} />;

  const toggleSort = (key: string) => {
    if (sortCol === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortCol(key);
      setSortDir('asc');
    }
  };

  return (
    <div className="space-y-3">
      {(searchable || toolbar) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {searchable ? (
            <div className="relative w-full max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--subtle)]" />
              <input
                ref={searchRef}
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={searchPlaceholder}
                className="h-8 w-full rounded-md border border-[var(--border)] bg-[var(--surface)] pl-8 pr-3 text-xs text-[var(--ink)] placeholder:text-[var(--subtle)] focus:border-[var(--accent)] focus:outline-none"
              />
            </div>
          ) : (
            <div />
          )}
          <div className="flex items-center gap-2">
            {toolbar}
            <span className="text-xs text-[var(--subtle)] tabular-nums">
              {filtered.length}
              {filtered.length !== rows.length ? ` of ${rows.length}` : ''}
            </span>
          </div>
        </div>
      )}

      {filtered.length === 0 ? (
        <EmptyState
          title={query ? 'No matching rows' : emptyTitle}
          description={query ? `Nothing matched "${query}".` : emptyDescription}
          action={query ? undefined : emptyAction}
        />
      ) : (
        <div className="overflow-x-auto rounded-[12px] border border-[var(--line-color)] bg-[var(--surface-inner)]">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-[var(--line-color)] bg-[var(--table-header)] text-xs font-semibold text-[var(--muted)]">
                {columns.map((col) => (
                  <th
                    key={col.key}
                    className={cn(
                      'px-4 py-3 whitespace-nowrap',
                      col.align === 'right' && 'text-right',
                      col.sortable && 'cursor-pointer select-none hover:text-[var(--ink)]',
                      col.className,
                    )}
                    onClick={col.sortable ? () => toggleSort(col.key) : undefined}
                  >
                    <span className="inline-flex items-center gap-1">
                      {col.header}
                      {col.sortable && sortCol === col.key ? (
                        sortDir === 'asc' ? (
                          <ArrowUp className="h-3 w-3" />
                        ) : (
                          <ArrowDown className="h-3 w-3" />
                        )
                      ) : null}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--line-color)]">
              {filtered.map((row, i) => (
                <tr
                  key={rowKey(row, i)}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  className={cn(
                    'transition-colors duration-100',
                    onRowClick ? 'cursor-pointer hover:bg-[var(--box-hover)]' : 'hover:bg-[var(--box-hover)]/70',
                  )}
                >
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      className={cn(
                        'px-4 py-3 align-middle text-[var(--ink)]',
                        col.align === 'right' && 'text-right tabular-nums',
                        col.className,
                      )}
                    >
                      {col.render(row)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
