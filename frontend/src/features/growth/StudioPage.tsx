import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { CheckCircle2, Clapperboard, ExternalLink, Film, Newspaper, Radio } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api } from '@/lib/api';

interface StudioStatusPayload {
  mode: 'external' | 'embedded';
  healthy: boolean;
  url_configured: boolean;
}

const STUDIO_SHORTCUTS = [
  {
    title: 'Content Pipeline',
    description: 'Draft posts, carousels, blog articles, and scheduled social queues.',
    path: '/admin/pipeline',
    icon: Clapperboard,
  },
  {
    title: 'Approval Queue',
    description: 'Review and approve outbound social posts and media drafts.',
    path: '/approvals',
    icon: CheckCircle2,
  },
  {
    title: 'Industry News & Carousels',
    description: 'Turn daily aerospace & deep-tech news feeds into visual carousels.',
    path: '/industry-news',
    icon: Newspaper,
  },
  {
    title: 'Video Studio & OBS Remote',
    description: 'Storyboards, HyperFrames renders, clips, and desktop OBS capture control.',
    path: '/admin/video',
    icon: Film,
  },
] as const;

export function StudioPage() {
  const [openingPath, setOpeningPath] = useState<string | null>(null);

  const statusQ = useQuery({
    queryKey: ['content-studio-status'],
    queryFn: () => api.get<StudioStatusPayload>('/api/marketing/studio/status'),
  });

  const launchStudio = async (next = '/admin/pipeline') => {
    setOpeningPath(next);
    try {
      await api.post('/api/marketing/studio/open', {});
      window.location.assign(next);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not open Content Studio');
      setOpeningPath(null);
    }
  };

  const status = statusQ.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Content Studio"
        description="Standalone media production microservice for video, carousels, industry news briefs, social publishing, and OBS remote control."
        actions={
          status ? (
            <div className="flex items-center gap-2">
              <StatusBadge
                status={
                  status.mode === 'external'
                    ? status.healthy
                      ? 'Microservice · Healthy'
                      : 'Microservice · Offline'
                    : 'Embedded Mode · Active'
                }
                tone={status.healthy ? 'ok' : 'bad'}
              />
            </div>
          ) : null
        }
      />

      <Panel
        title="Launch Content Studio Workspace"
        description="Signs you in seamlessly via Core Platform RBAC — your session and role stay synchronized across services."
        actions={
          <Button
            variant="primary"
            size="sm"
            loading={openingPath === '/admin/pipeline'}
            icon={<Radio className="h-3.5 w-3.5" />}
            onClick={() => void launchStudio('/admin/pipeline')}
          >
            Open Full Studio
          </Button>
        }
      >
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {STUDIO_SHORTCUTS.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.path}
                type="button"
                disabled={openingPath !== null}
                onClick={() => void launchStudio(item.path)}
                className="group flex items-start justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--canvas)]/60 p-4 text-left transition-colors hover:border-[var(--accent)] hover:bg-[var(--surface-hover)] disabled:opacity-60 cursor-pointer"
              >
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent)]/12 text-[var(--accent)]">
                    <Icon className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-sm font-semibold text-[var(--ink)]">{item.title}</div>
                    <p className="mt-0.5 text-xs text-[var(--muted)]">{item.description}</p>
                  </div>
                </div>
                <ExternalLink className="mt-1 h-4 w-4 shrink-0 text-[var(--subtle)] group-hover:text-[var(--accent)]" />
              </button>
            );
          })}
        </div>
      </Panel>
    </div>
  );
}
