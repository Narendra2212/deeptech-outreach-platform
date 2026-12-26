import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { cn } from '@/lib/cn';

export interface HubSection {
  id: string;
  label: string;
  path: string;
  render: () => ReactNode;
}

interface WorkspaceHubProps {
  hubLabel: string;
  sections: HubSection[];
  activeId: string;
}

/**
 * Clean, lightweight top-level workspace switcher inside each of the 7 hubs.
 * Keeps the sidebar minimal while giving instant 1-click flow between closely related tools.
 */
export function WorkspaceHub({ hubLabel, sections, activeId }: WorkspaceHubProps) {
  const navigate = useNavigate();
  const current = sections.find((s) => s.id === activeId) ?? sections[0];

  return (
    <div>
      {sections.length > 1 ? (
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
          <div className="flex items-center gap-1.5 overflow-x-auto" role="navigation" aria-label={hubLabel}>
            {sections.map((s) => {
              const active = s.id === current.id;
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => navigate(s.path)}
                  className={cn(
                    'rounded-md px-3 py-1.5 text-xs font-medium transition-colors duration-100 whitespace-nowrap cursor-pointer',
                    active
                      ? 'bg-[var(--ink)] text-[var(--canvas)]'
                      : 'text-[var(--muted)] hover:bg-[var(--surface-subtle)] hover:text-[var(--ink)]',
                  )}
                >
                  {s.label}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
      {current.render()}
    </div>
  );
}
