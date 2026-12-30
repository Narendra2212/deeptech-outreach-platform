import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Panel } from '@/components/ui/PagePrimitives';

const PIE_COLORS = ['#6d4cd9', '#10b981', '#0ea5e9', '#f59e0b', '#f43f5e', '#8b5cf6'];

export interface CampaignChartsProps {
  dailySeries: { date: string; sent: number; reverted: number; failed: number }[];
  funnel: { stage: string; count: number }[];
  replyBreakdown: { name: string; count: number }[];
}

export function CampaignAnalyticsCharts({
  dailySeries,
  funnel,
  replyBreakdown,
}: CampaignChartsProps) {
  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <Panel
        className="lg:col-span-2"
        title="Daily Sent vs. Reverts"
        description="Per-day email delivery volume and tracked replies"
      >
        {dailySeries.length === 0 ? (
          <div className="flex h-56 items-center justify-center text-xs text-[var(--muted)]">
            Upload an Excel sheet or scrape prospects, then send (or Dry-Run) to populate live graphs.
          </div>
        ) : (
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={dailySeries} margin={{ top: 8, right: 12, left: -16, bottom: 0 }}>
                <defs>
                  <linearGradient id="sentGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#6d4cd9" stopOpacity={0.35} />
                    <stop offset="95%" stopColor="#6d4cd9" stopOpacity={0.02} />
                  </linearGradient>
                  <linearGradient id="revGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.4} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: 'var(--muted)' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--muted)' }} />
                <Tooltip
                  contentStyle={{
                    background: 'var(--surface-solid, #fff)',
                    borderColor: 'var(--border)',
                    borderRadius: 12,
                    fontSize: 12,
                  }}
                />
                <Area
                  type="monotone"
                  dataKey="sent"
                  name="Sent"
                  stroke="#6d4cd9"
                  strokeWidth={2}
                  fill="url(#sentGrad)"
                />
                <Area
                  type="monotone"
                  dataKey="reverted"
                  name="Reverts"
                  stroke="#10b981"
                  strokeWidth={2}
                  fill="url(#revGrad)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        )}
      </Panel>

      <Panel title="Funnel & Revert Breakdown" description="Imported → Sent → Reverted">
        <div className="h-56 w-full">
          {replyBreakdown.length > 0 ? (
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={replyBreakdown}
                  dataKey="count"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  innerRadius={48}
                  outerRadius={76}
                  paddingAngle={3}
                >
                  {replyBreakdown.map((entry, idx) => (
                    <Cell key={entry.name} fill={PIE_COLORS[idx % PIE_COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip
                  contentStyle={{
                    background: 'var(--surface-solid, #fff)',
                    borderColor: 'var(--border)',
                    borderRadius: 12,
                    fontSize: 12,
                  }}
                />
              </PieChart>
            </ResponsiveContainer>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={funnel} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                <XAxis dataKey="stage" tick={{ fontSize: 11, fill: 'var(--muted)' }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: 'var(--muted)' }} />
                <Tooltip
                  contentStyle={{
                    background: 'var(--surface-solid, #fff)',
                    borderColor: 'var(--border)',
                    borderRadius: 12,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="count" name="Recipients" fill="#6d4cd9" radius={[8, 8, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </Panel>
    </div>
  );
}
