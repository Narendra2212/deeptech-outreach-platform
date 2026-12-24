/* Tasks and follow-ups: my next actions, approvals, tasks and notifications. */

import { api, date, dateTime, money } from '../api.js';
import { state, toast } from '../app.js';
import { ask, button, html, people, pill, reload, show, table } from '../ui.js';

/** Where the records behind an approval or a task are shown. */
const PAGES = {
  campaign: 'campaigns', grant_application: 'grants/applications', investor_target: 'fundraising/targets',
  investor_firm: 'fundraising/investors', sales_account: 'sales/accounts', sales_lead: 'sales/leads',
  sales_opportunity: 'sales/opportunities', investor_meeting: 'meetings', content_output: 'marketing/outputs',
  milestone: 'projects/milestones', budget: 'spending/budgets', purchase: 'spending/purchases', bill: 'spending/bills', company_document: 'documents', tax_paper: 'tax/papers',
};
const about = (item, text) => (PAGES[item.subject_type]
  ? html`<a href="#/${PAGES[item.subject_type]}/${item.subject_id}"><strong>${text}</strong></a>` : html`<strong>${text}</strong>`);

export async function renderInbox(host) {
  const [next, approvals, tasks, notices, colleagues] = await Promise.all([
    api.get('/api/tasks/next'),
    api.get('/api/approvals'),
    api.get('/api/tasks'),
    api.get('/api/notifications'),
    people(),
  ]);
  const names = Object.fromEntries(colleagues);

  const taskFields = (task = {}) => [
    { name: 'title', label: 'Task', required: true, value: task.title },
    { name: 'description', label: 'Details', type: 'textarea', value: task.description },
    { name: 'assignee_id', label: 'Assigned to', options: colleagues, whole: true, value: task.assignee_id },
    { name: 'priority', label: 'Priority', options: ['low', 'medium', 'high', 'critical'], value: task.priority ?? 'medium', required: true },
    { name: 'due_at', label: 'Due', type: 'date', value: task.due_at?.slice(0, 10) },
    {
      name: 'acceptance_criteria', label: 'Done when', type: 'textarea', value: task.acceptance_criteria,
      hint: 'If filled in, the task cannot be completed without evidence.',
    },
  ];

  show(
    host,
    html`<h1>Tasks and follow-ups</h1>
      ${state.me.verified ? '' : html`<div class="banner warn">You are using a shared key. Sign in
        with your own account to approve anything.</div>`}
      <div class="panel"><h2>My next actions</h2>
        <p class="muted">${next.total ? `${next.total} in the next two weeks, ${next.late} late.` : ''}</p>
        ${table(
          [
            ['', (a) => pill(a.late ? 'overdue' : a.kind)],
            ['What', (a) => html`${a.link === '#/inbox' ? html`<strong>${a.title}</strong>` : html`<a href="${a.link}"><strong>${a.title}</strong></a>`}
              <div class="muted">${a.why}</div>`],
            ['When', (a) => a.due_at && dateTime(a.due_at)],
          ],
          next.items,
          'Nothing waits for you.',
        )}</div>
      <div class="panel"><h2>Approvals</h2>
        ${table(
          [
            ['Request', (r) => html`${about(r, r.summary)}<div class="muted">asked by ${r.requested_by}, ${dateTime(r.requested_at)}</div>`],
            ['Amount', (r) => r.amount && money(r.amount, r.currency), 'num'],
            ['Approvals', (r) => `${r.decisions.filter((d) => d.approved).length} of ${r.approvals_required}`],
            ['', (r) => r.can_decide
              ? html`<div class="inline-actions">${button('approve', 'Approve', { id: r.id, summary: r.summary }, 'small primary')}
                  ${button('reject', 'Reject', { id: r.id })}</div>`
              : html`<span class="muted">needs someone else</span>`],
          ],
          approvals.items,
          'No approvals are waiting.',
        )}</div>
      <div class="panel"><div class="panel-head"><h2>Tasks</h2>${button('add', 'New task', {}, 'primary')}</div>
        ${table(
          [
            ['Task', (t) => html`${about(t, t.title)}<div class="muted pre">${t.description}</div>`],
            ['State', (t) => html`${pill(t.state)} ${t.is_overdue ? pill('overdue') : ''}`],
            ['Priority', (t) => t.priority],
            ['Assigned to', (t) => names[t.assignee_id]],
            ['Due', (t) => t.due_at && date(t.due_at)],
            ['', (t) => html`<div class="inline-actions">${button('done', 'Complete', { id: t.id, criteria: t.acceptance_criteria })}
              ${button('edit', 'Edit', { id: t.id })}</div>`],
          ],
          tasks.items,
          'No open tasks.',
        )}</div>
      <div class="panel"><div class="panel-head"><h2>Notifications</h2>
        ${notices.items.length ? button('read', 'Mark all read') : ''}</div>
        ${notices.items.length
          ? html`<ul class="plain">${notices.items.map(
              (n) => html`<li><span class="muted">${dateTime(n.created_at)}</span>
                ${n.link?.startsWith('#/') && n.link !== '#/inbox' ? html`<a href="${n.link}">${n.message}</a>` : n.message}</li>`,
            )}</ul>`
          : html`<p class="empty">Nothing new.</p>`}</div>`,
    {
      approve: async ({ id, summary }) => {
        if (!window.confirm(`Approve this?\n\n${summary}`)) return;
        await api.post(`/api/approvals/${id}/decision`, { approve: true });
        toast('Approved');
        reload();
      },
      reject: ({ id }) =>
        ask('Reject this request', [{ name: 'reason', label: 'Reason', type: 'textarea', required: true }], async (v) => {
          await api.post(`/api/approvals/${id}/decision`, { approve: false, ...v });
          reload();
        }, 'Reject'),
      add: () => ask('New task', taskFields(), async (v) => {
        await api.post('/api/tasks', v);
        reload();
      }),
      edit: ({ id }) => {
        const task = tasks.items.find((t) => t.id === id);
        ask('Edit task', [
          ...taskFields(task).map((f) => ({ ...f, clear: !f.required })),
          { name: 'state', label: 'State', required: true, value: task.state,
            options: ['open', 'in_progress', 'blocked', 'review', 'cancelled'] },
        ], async (v) => {
          await api.patch(`/api/tasks/${id}`, v);
          reload();
        });
      },
      done: ({ id, criteria }) =>
        ask('Complete task', [
          { name: 'completion_evidence', label: 'Evidence', type: 'textarea', required: Boolean(criteria), hint: criteria },
        ], async (v) => {
          await api.patch(`/api/tasks/${id}`, { ...v, state: 'completed' });
          reload();
        }, 'Complete'),
      read: async () => {
        await api.post('/api/notifications/read');
        reload();
      },
    },
  );
}
