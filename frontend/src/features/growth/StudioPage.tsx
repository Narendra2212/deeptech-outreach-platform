import { useState } from 'react';
import { Clapperboard, ExternalLink } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { PageHeader, Panel } from '@/components/ui/PagePrimitives';
import { api } from '@/lib/api';

export function StudioPage() {
  const [opening, setOpening] = useState(false);

  const launchStudio = async (next = '/admin/pipeline') => {
    setOpening(true);
    try {
      await api.post('/api/marketing/studio/open', {});
      window.location.assign(next);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not open Content studio');
      setOpening(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Content studio"
        description="Video production, industry news briefs, social publishing, and OBS remote control."
      />
      <Panel
        title="Launch Content Studio workspace"
        description="Content Studio runs its own multi-stage media pipeline and signs you in automatically using your current session."
      >
        <div className="flex flex-wrap items-center gap-3">
          <Button
            variant="primary"
            loading={opening}
            icon={<Clapperboard className="h-4 w-4" />}
            onClick={() => void launchStudio('/admin/pipeline')}
          >
            Open Content Studio
          </Button>
          <Button
            variant="secondary"
            disabled={opening}
            icon={<ExternalLink className="h-4 w-4" />}
            onClick={() => void launchStudio('/approvals')}
          >
            Open Studio Approvals
          </Button>
        </div>
      </Panel>
    </div>
  );
}
