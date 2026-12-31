import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Globe } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { Panel } from '@/components/ui/PagePrimitives';
import { api } from '@/lib/api';
import { useJelly } from '@/lib/jelly';

interface DirectScrapeResult {
  sites_scanned: number;
  discovered: number;
  prospects: any[];
  skipped_sites: { url: string; reason: string }[];
}

export interface UrlScraperTabProps {
  activeCampaignId: number | null;
  activeCampaignName?: string;
  onImported: () => void;
}

export function UrlScraperTab({
  activeCampaignId,
  activeCampaignName,
  onImported,
}: UrlScraperTabProps) {
  const jelly = useJelly();
  const [directUrlsText, setDirectUrlsText] = useState('');
  const [directAudience, setDirectAudience] = useState<'investors' | 'customers'>('investors');
  const [directScrapeRes, setDirectScrapeRes] = useState<DirectScrapeResult | null>(null);

  const scrapeDirectUrls = useMutation({
    mutationFn: async () => {
      const urls = directUrlsText
        .split(/[\n,]+/)
        .map((u) => u.trim())
        .filter(Boolean);
      if (urls.length === 0) throw new Error('Paste at least one website URL');
      jelly.setExpression('thinking', `Scraping ${urls.length} website(s) for VC details…`);
      return api.post<DirectScrapeResult>('/api/v2/campaigns/scrape-urls', {
        urls,
        audience: directAudience,
      });
    },
    onSuccess: (res) => {
      setDirectScrapeRes(res);
      if (res.discovered === 0) {
        const firstReason = res.skipped_sites?.[0]?.reason;
        const msg = firstReason
          ? `Scraped ${res.sites_scanned} site(s) with 0 emails found (${firstReason}).`
          : `Scraped ${res.sites_scanned} site(s) with 0 published contact emails found.`;
        jelly.setExpression('alert', msg);
        toast.warning(msg);
      } else {
        jelly.setExpression(
          'proud',
          `Found ${res.discovered} prospect(s) from ${res.sites_scanned} site(s).`,
        );
        toast.success(`Scraped ${res.sites_scanned} site(s) · found ${res.discovered} contact(s)`);
      }
    },
    onError: (err: Error) => {
      jelly.setExpression('alert', err.message);
      toast.error(err.message);
    },
  });

  const saveIntoCampaign = useMutation({
    mutationFn: async () => {
      if (!activeCampaignId) throw new Error('Select a campaign first');
      const urls = directUrlsText
        .split(/[\n,]+/)
        .map((u) => u.trim())
        .filter(Boolean);
      return api.post(`/api/v2/campaigns/${activeCampaignId}/ai-scrape`, {
        query: activeCampaignName ?? 'Direct URL scrape',
        geography: '',
        max_results: Math.min(25, Math.max(1, urls.length)),
        seed_urls: urls,
        character: directAudience === 'investors' ? 'atlas' : 'scout',
        auto_personalize: true,
      });
    },
    onSuccess: () => {
      toast.success(`Imported scraped contacts into "${activeCampaignName}"`);
      onImported();
    },
    onError: (err: Error) => toast.error(err.message),
  });

  return (
    <div className="space-y-4">
      <Panel
        title="Direct Website URL Scraper (VCs & Prospects)"
        description="Paste any public VC fund or company URLs (one per line) to extract organization names, published emails, and thesis quotes directly — also callable via POST /api/v2/campaigns/scrape-urls."
      >
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <label className="text-xs font-medium text-[var(--muted)]">
              Audience:
              <select
                value={directAudience}
                onChange={(e) => setDirectAudience(e.target.value as 'investors' | 'customers')}
                className="ml-2 rounded-[8px] border border-[var(--line-color)] bg-[var(--surface-inner)] px-2.5 py-1 text-xs text-[var(--ink)]"
              >
                <option value="investors">Investors / VCs</option>
                <option value="customers">B2B Customers</option>
              </select>
            </label>
          </div>
          <textarea
            rows={5}
            value={directUrlsText}
            onChange={(e) => setDirectUrlsText(e.target.value)}
            placeholder={'https://specialeinvest.com\nhttps://pi-ventures.in\nhttps://blume.vc'}
            className="w-full rounded-[10px] border border-[var(--line-color)] bg-[var(--surface-inner)] p-3 font-mono text-xs text-[var(--ink)] focus:outline-none focus:ring-2 focus:ring-[var(--accent)]"
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="primary"
              loading={scrapeDirectUrls.isPending}
              icon={<Globe className="h-3.5 w-3.5" />}
              onClick={() => scrapeDirectUrls.mutate()}
            >
              Scrape URLs
            </Button>
            {directScrapeRes && directScrapeRes.prospects.length > 0 && activeCampaignId ? (
              <Button
                size="sm"
                variant="secondary"
                loading={saveIntoCampaign.isPending}
                onClick={() => saveIntoCampaign.mutate()}
              >
                Save into Active Campaign ({activeCampaignName})
              </Button>
            ) : null}
          </div>
        </div>
      </Panel>

      {directScrapeRes ? (
        <div className="space-y-4">
          <DataTable
            rows={directScrapeRes.prospects}
            rowKey={(r, i) => r.email ?? r.website ?? i}
            emptyTitle="No published contacts found on those URLs"
            columns={[
              {
                key: 'organization',
                header: 'VC / Organization',
                render: (r) => <span className="text-xs font-semibold">{r.organization}</span>,
              },
              {
                key: 'email',
                header: 'Published Email',
                render: (r) => <span className="font-mono text-xs">{r.email}</span>,
              },
              {
                key: 'website',
                header: 'Website',
                render: (r) => (
                  <a
                    href={r.website}
                    target="_blank"
                    rel="noreferrer"
                    className="text-xs text-[var(--accent-ink)] underline"
                  >
                    {r.website}
                  </a>
                ),
              },
              {
                key: 'facts',
                header: 'Extracted Thesis / Facts',
                render: (r) => (
                  <div className="max-w-md line-clamp-2 text-xs text-[var(--muted)]">
                    {(r.facts ?? []).map((f: any) => f.quote).join(' · ') || '—'}
                  </div>
                ),
              },
            ]}
          />
          {directScrapeRes.skipped_sites.length > 0 ? (
            <Panel title="Skipped URLs">
              <ul className="space-y-1 text-xs text-[var(--muted)]">
                {directScrapeRes.skipped_sites.map((s, idx) => (
                  <li key={idx}>
                    <code className="font-mono">{s.url}</code> — {s.reason}
                  </li>
                ))}
              </ul>
            </Panel>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
