import {
  Bot,
  Briefcase,
  CheckSquare,
  LayoutDashboard,
  Settings,
  TrendingUp,
  Wallet,
  type LucideIcon,
} from 'lucide-react';

export interface PrimaryNavItem {
  id: string;
  label: string;
  shortLabel: string;
  path: string;
  matchPrefixes: string[];
  icon: LucideIcon;
  needs?: string[];
  group: 'workspace' | 'system';
}

export interface JumpTarget {
  id: string;
  label: string;
  group: string;
  path: string;
  needs?: string[];
  keywords: string[];
}

/** 7 focused top-level hubs in the Postiz-style slim icon rail — zero clutter. */
export const PRIMARY_NAV: PrimaryNavItem[] = [
  {
    id: 'overview',
    label: 'Command',
    shortLabel: 'Command',
    path: '/overview',
    matchPrefixes: ['/overview'],
    icon: LayoutDashboard,
    group: 'workspace',
  },
  {
    id: 'work',
    label: 'Work & Inbox',
    shortLabel: 'Work',
    path: '/work',
    matchPrefixes: ['/work', '/inbox', '/tasks', '/projects', '/meetings', '/weekly'],
    icon: CheckSquare,
    group: 'workspace',
  },
  {
    id: 'growth',
    label: 'Sales & Outreach',
    shortLabel: 'Outreach',
    path: '/growth',
    matchPrefixes: ['/growth', '/sales', '/campaigns', '/directory', '/marketing', '/studio'],
    icon: Briefcase,
    needs: ['sales.read', 'fundraising.read', 'marketing.read'],
    group: 'workspace',
  },
  {
    id: 'capital',
    label: 'Fundraising & Grants',
    shortLabel: 'Capital',
    path: '/capital',
    matchPrefixes: ['/capital', '/fundraising', '/grants', '/papers'],
    icon: TrendingUp,
    needs: ['fundraising.read'],
    group: 'workspace',
  },
  {
    id: 'money',
    label: 'Finance & Tax',
    shortLabel: 'Finance',
    path: '/money',
    matchPrefixes: ['/money', '/finance', '/banking', '/spending', '/tax', '/compliance', '/erp'],
    icon: Wallet,
    needs: ['finance.read', 'spending.read', 'tax.read', 'compliance.read'],
    group: 'workspace',
  },
  {
    id: 'automation',
    label: 'AI & Automation',
    shortLabel: 'Agents',
    path: '/automation',
    matchPrefixes: ['/automation', '/agents', '/automations', '/skills'],
    icon: Bot,
    needs: ['agents.read', 'settings.read', 'sales.read', 'fundraising.read', 'marketing.read'],
    group: 'system',
  },
  {
    id: 'system',
    label: 'Settings & Admin',
    shortLabel: 'Settings',
    path: '/system',
    matchPrefixes: ['/system', '/settings', '/company', '/documents', '/team', '/admin', '/account'],
    icon: Settings,
    group: 'system',
  },
];

/** Every sub-workspace remains 1-keystroke reachable via Ctrl+K Command Palette. */
export const ALL_JUMP_TARGETS: JumpTarget[] = [
  { id: 'overview', label: 'Command Center (Overview)', group: 'Command', path: '/overview', keywords: ['home', 'summary', 'dashboard'] },

  { id: 'inbox', label: 'Approvals & Inbox', group: 'Work & Inbox', path: '/work/inbox', keywords: ['approvals', 'pending', 'notifications'] },
  { id: 'tasks', label: 'Task Planner & Board', group: 'Work & Inbox', path: '/work/tasks', keywords: ['kanban', 'board', 'todo', 'workload'] },
  { id: 'projects', label: 'Projects & Milestones', group: 'Work & Inbox', path: '/work/projects', needs: ['projects.read'], keywords: ['milestones', 'timeline'] },
  { id: 'meetings', label: 'Meetings', group: 'Work & Inbox', path: '/work/meetings', needs: ['sales.read', 'fundraising.read'], keywords: ['calls', 'calendar', 'notes'] },
  { id: 'weekly', label: 'Weekly Reports', group: 'Work & Inbox', path: '/work/reports', needs: ['reports.read'], keywords: ['digest', 'executive'] },

  { id: 'sales', label: 'Sales CRM (Leads, Deals, Orders)', group: 'Sales & Outreach', path: '/growth/sales', needs: ['sales.read'], keywords: ['b2b', 'leads', 'accounts', 'opportunities', 'tenders', 'products'] },
  { id: 'campaigns', label: 'Email Campaigns', group: 'Sales & Outreach', path: '/growth/campaigns', needs: ['sales.read', 'fundraising.read'], keywords: ['outreach', 'sequences', 'ai email'] },
  { id: 'directory', label: 'Directory', group: 'Sales & Outreach', path: '/growth/directory', needs: ['sales.read', 'fundraising.read'], keywords: ['contacts', 'companies', 'tags'] },
  { id: 'marketing', label: 'Marketing Briefs & Calendar', group: 'Sales & Outreach', path: '/growth/marketing', needs: ['marketing.read'], keywords: ['content', 'plans', 'posts'] },
  { id: 'studio', label: 'Content Studio', group: 'Sales & Outreach', path: '/growth/studio', needs: ['marketing.read'], keywords: ['video', 'social', 'growth os'] },

  { id: 'fundraising', label: 'Fundraising & Investors', group: 'Fundraising & Grants', path: '/capital/fundraising', needs: ['fundraising.read'], keywords: ['rounds', 'vc', 'data room', 'pitch'] },
  { id: 'grants', label: 'Grants & Applications', group: 'Fundraising & Grants', path: '/capital/grants', needs: ['fundraising.read'], keywords: ['non-dilutive', 'schemes', 'funding'] },
  { id: 'papers', label: 'Prepared Papers', group: 'Fundraising & Grants', path: '/capital/papers', keywords: ['memos', 'briefs', 'markdown'] },

  { id: 'finance', label: 'Finance & Runway', group: 'Finance & Tax', path: '/money/finance', needs: ['finance.read'], keywords: ['burn', 'runway', 'periods'] },
  { id: 'banking', label: 'Banking & Reconciliation', group: 'Finance & Tax', path: '/money/banking', needs: ['finance.read'], keywords: ['statements', 'razorpayx'] },
  { id: 'spending', label: 'Spending, Budgets & Bills', group: 'Finance & Tax', path: '/money/spending', needs: ['spending.read'], keywords: ['expenses', 'vendors', 'purchases', 'cash'] },
  { id: 'tax', label: 'GST & TDS', group: 'Finance & Tax', path: '/money/tax', needs: ['tax.read'], keywords: ['india', 'gstr-2b', 'invoices', 'filings'] },
  { id: 'compliance', label: 'Compliance Calendar', group: 'Finance & Tax', path: '/money/compliance', needs: ['compliance.read'], keywords: ['roc', 'filings', 'deadlines'] },
  { id: 'erp', label: 'ERPNext Operations', group: 'Finance & Tax', path: '/money/erp', keywords: ['erpnext', 'accounting'] },

  { id: 'agents', label: 'AI Agents & CFO Skills', group: 'AI & Automation', path: '/automation/agents', needs: ['agents.read'], keywords: ['llm', 'cfo', 'runs'] },
  { id: 'automations', label: 'Automation Jobs & Workflow Rules', group: 'AI & Automation', path: '/automation/jobs', needs: ['settings.read', 'sales.read', 'fundraising.read', 'marketing.read'], keywords: ['cron', 'schedules', 'rules'] },
  { id: 'skills', label: 'Skills Library', group: 'AI & Automation', path: '/automation/skills', keywords: ['prompts', 'playbooks'] },

  { id: 'settings', label: 'Settings & Credentials', group: 'Settings & Admin', path: '/system/settings', needs: ['settings.read'], keywords: ['api keys', 'openai', 'gmail'] },
  { id: 'company', label: 'Company Profile', group: 'Settings & Admin', path: '/system/company', needs: ['fundraising.read'], keywords: ['facts', 'trl', 'sectors'] },
  { id: 'documents', label: 'Company Documents', group: 'Settings & Admin', path: '/system/documents', needs: ['documents.read'], keywords: ['vault', 'contracts'] },
  { id: 'team', label: 'Teams & Leave', group: 'Settings & Admin', path: '/system/team', keywords: ['people', 'away'] },
  { id: 'admin', label: 'Admin & Audit Log', group: 'Settings & Admin', path: '/system/admin', needs: ['admin.read'], keywords: ['users', 'roles', 'invites', 'audit'] },
  { id: 'account', label: 'My Account & 2FA', group: 'Settings & Admin', path: '/system/account', keywords: ['password', 'sessions', '2fa'] },
];

/** Converts legacy backend hash links like "#/sales/leads" to clean React paths. */
export function resolveBackendLink(link?: string): string {
  if (!link) return '/overview';
  const clean = link.replace(/^#/, '').replace(/^\/+/, '/');
  if (clean.startsWith('/inbox')) return '/work/inbox';
  if (clean.startsWith('/tasks')) return '/work/tasks';
  if (clean.startsWith('/projects')) return '/work/projects';
  if (clean.startsWith('/meetings')) return '/work/meetings';
  if (clean.startsWith('/weekly')) return '/work/reports';
  if (clean.startsWith('/sales')) return '/growth/sales';
  if (clean.startsWith('/campaigns')) return '/growth/campaigns';
  if (clean.startsWith('/directory')) return '/growth/directory';
  if (clean.startsWith('/marketing')) return '/growth/marketing';
  if (clean.startsWith('/studio')) return '/growth/studio';
  if (clean.startsWith('/fundraising')) return '/capital/fundraising';
  if (clean.startsWith('/grants')) return '/capital/grants';
  if (clean.startsWith('/papers')) return '/capital/papers';
  if (clean.startsWith('/finance')) return '/money/finance';
  if (clean.startsWith('/banking')) return '/money/banking';
  if (clean.startsWith('/spending')) return '/money/spending';
  if (clean.startsWith('/tax')) return '/money/tax';
  if (clean.startsWith('/compliance')) return '/money/compliance';
  if (clean.startsWith('/erp')) return '/money/erp';
  if (clean.startsWith('/agents')) return '/automation/agents';
  if (clean.startsWith('/automations')) return '/automation/jobs';
  if (clean.startsWith('/skills')) return '/automation/skills';
  if (clean.startsWith('/settings')) return '/system/settings';
  if (clean.startsWith('/company')) return '/system/company';
  if (clean.startsWith('/documents')) return '/system/documents';
  if (clean.startsWith('/team')) return '/system/team';
  if (clean.startsWith('/admin')) return '/system/admin';
  if (clean.startsWith('/account')) return '/system/account';
  return clean;
}
