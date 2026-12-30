import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/Button';
import { DataTable } from '@/components/ui/DataTable';
import { PageHeader, StatStrip } from '@/components/ui/PagePrimitives';
import { StatusBadge } from '@/components/ui/StatusBadge';
import { api, formatMoney, getOperator } from '@/lib/api';

export function FinancePage() {
  const qc = useQueryClient();
  const [basis, setBasis] = useState(() => sessionStorage.getItem('aerora.basis') || 'actual');
  const [openingCash, setOpeningCash] = useState(() => sessionStorage.getItem('aerora.openingCash') || '0');

  const periodsQ = useQuery({
    queryKey: ['finance-periods', basis],
    queryFn: () => api.get<any>('/api/finance/periods', { basis }),
  });

  const metricsQ = useQuery({
    queryKey: ['finance-metrics', basis, openingCash],
    queryFn: () =>
      api.get<any>('/api/finance/metrics', {
        basis,
        opening_cash: openingCash.trim() || '0',
      }),
  });

  const review = useMutation({
    mutationFn: ({ id, op, reason }: { id: number; op: 'approve' | 'reject'; reason: string }) =>
      api.post(`/api/finance/periods/${id}/${op}`, { actor: getOperator(), reason }),
    onSuccess: (_, v) => {
      toast.success(v.op === 'approve' ? 'Period approved' : 'Period rejected');
      void qc.invalidateQueries({ queryKey: ['finance-periods'] });
    },
    onError: (e: Error) => toast.error(e.message),
  });

  const periods = Array.isArray(periodsQ.data) ? periodsQ.data : (periodsQ.data?.periods ?? periodsQ.data?.items ?? []);
  const m = metricsQ.data ?? {};

  return (
    <div>
      <PageHeader
        title="Finance & Runway"
        description="Deterministic financial periods, burn rate, and runway computed by the backend engine."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={basis}
              onChange={(e) => {
                setBasis(e.target.value);
                sessionStorage.setItem('aerora.basis', e.target.value);
              }}
              className="h-8 rounded-md border border-[var(--border-strong)] bg-[var(--surface)] px-2.5 text-xs text-[var(--ink)]"
            >
              <option value="actual">Actual</option>
              <option value="forecast">Forecast</option>
              <option value="assumption">Assumption</option>
            </select>
            <input
              type="text"
              value={openingCash}
              onChange={(e) => {
                setOpeningCash(e.target.value);
                sessionStorage.setItem('aerora.openingCash', e.target.value);
              }}
              placeholder="Opening cash (optional)"
              className="h-8 w-44 rounded-md border border-[var(--border-strong)] bg-[var(--surface)] px-2.5 text-xs font-mono text-[var(--ink)]"
            />
          </div>
        }
      />

      <StatStrip
        items={[
          { label: 'Ending cash', value: formatMoney(m.cash ?? m.ending_cash ?? m.cash_balance) },
          { label: 'Monthly burn', value: formatMoney(m.net_burn ?? m.monthly_burn) },
          { label: 'Runway (months)', value: m.runway_months ?? '—' },
          { label: 'Total revenue', value: formatMoney(m.revenue ?? m.total_revenue) },
        ]}
      />

      <DataTable
        rows={periods}
        loading={periodsQ.isLoading}
        rowKey={(r, i) => r.id ?? i}
        emptyTitle="No financial periods recorded"
        columns={[
          { key: 'period', header: 'Period', sortable: true, render: (r) => <span className="font-mono text-xs font-medium">{r.month ?? r.period ?? r.id}</span> },
          {
            key: 'revenue',
            header: 'Revenue',
            align: 'right',
            render: (r) => {
              const rev =
                r.revenue ??
                (r.saas !== undefined
                  ? String(
                      Number(r.saas || 0) +
                        Number(r.ads || 0) +
                        Number(r.fde || 0) +
                        Number(r.other_rev || 0),
                    )
                  : undefined);
              return formatMoney(rev);
            },
          },
          {
            key: 'expenses',
            header: 'Expenses',
            align: 'right',
            render: (r) => {
              const exp =
                r.expenses ??
                r.total_expenses ??
                (r.payroll !== undefined
                  ? String(
                      Number(r.payroll || 0) +
                        Number(r.infra || 0) +
                        Number(r.other || 0),
                    )
                  : undefined);
              return formatMoney(exp);
            },
          },
          {
            key: 'net',
            header: 'Net',
            align: 'right',
            render: (r) => {
              if (r.net_income !== undefined || r.net !== undefined) {
                return formatMoney(r.net_income ?? r.net);
              }
              if (r.saas !== undefined || r.payroll !== undefined) {
                const rev =
                  Number(r.saas || 0) +
                  Number(r.ads || 0) +
                  Number(r.fde || 0) +
                  Number(r.other_rev || 0);
                const exp = Number(r.payroll || 0) + Number(r.infra || 0) + Number(r.other || 0);
                return formatMoney(String(rev - exp));
              }
              return '—';
            },
          },
          { key: 'status', header: 'Status', render: (r) => <StatusBadge status={r.review_status ?? r.status ?? 'draft'} /> },
          {
            key: 'actions',
            header: '',
            align: 'right',
            render: (r) =>
              (r.review_status ?? r.status) !== 'approved' && !r.is_approved ? (
                <div className="inline-flex gap-1.5">
                  <Button
                    size="sm"
                    variant="secondary"
                    icon={<Check className="h-3 w-3" />}
                    onClick={() => review.mutate({ id: r.id, op: 'approve', reason: 'Verified' })}
                  >
                    Approve
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    icon={<X className="h-3 w-3" />}
                    onClick={() => {
                      const reason = window.prompt('Rejection reason:') || 'Rejected';
                      review.mutate({ id: r.id, op: 'reject', reason });
                    }}
                  >
                    Reject
                  </Button>
                </div>
              ) : null,
          },
        ]}
      />
    </div>
  );
}
