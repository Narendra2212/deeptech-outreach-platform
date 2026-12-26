import { BrowserRouter, Navigate, Route, Routes, useParams } from 'react-router-dom';
import { AppShell } from '@/components/AppShell';
import { WorkspaceHub, type HubSection } from '@/components/WorkspaceHub';
import { LoginGate } from '@/features/auth/LoginGate';
import { FundraisingPage } from '@/features/capital/FundraisingPage';
import { GrantsPage } from '@/features/capital/GrantsPage';
import { PapersPage } from '@/features/capital/PapersPage';
import { InboxPage } from '@/features/command/InboxPage';
import { MeetingsPage } from '@/features/command/MeetingsPage';
import { OverviewPage } from '@/features/command/OverviewPage';
import { TasksPage } from '@/features/command/TasksPage';
import { WeeklyReportsPage } from '@/features/command/WeeklyReportsPage';
import { BankingPage } from '@/features/finance/BankingPage';
import { CompliancePage } from '@/features/finance/CompliancePage';
import { ErpPage } from '@/features/finance/ErpPage';
import { FinancePage } from '@/features/finance/FinancePage';
import { SpendingPage } from '@/features/finance/SpendingPage';
import { TaxPage } from '@/features/finance/TaxPage';
import { CampaignsPage } from '@/features/growth/CampaignsPage';
import { DirectoryPage } from '@/features/growth/DirectoryPage';
import { MarketingPage } from '@/features/growth/MarketingPage';
import { SalesPage } from '@/features/growth/SalesPage';
import { StudioPage } from '@/features/growth/StudioPage';
import { CompanyPage } from '@/features/organization/CompanyPage';
import { DocumentsPage } from '@/features/organization/DocumentsPage';
import { ProjectsPage } from '@/features/organization/ProjectsPage';
import { TeamPage } from '@/features/organization/TeamPage';
import { AccountPage } from '@/features/system/AccountPage';
import { AdminPage } from '@/features/system/AdminPage';
import { AgentsPage } from '@/features/system/AgentsPage';
import { AutomationsPage } from '@/features/system/AutomationsPage';
import { SettingsPage } from '@/features/system/SettingsPage';
import { SkillsPage } from '@/features/system/SkillsPage';
import { useAuth } from '@/lib/auth';

function WorkHub() {
  const { section = 'inbox' } = useParams();
  const sections: HubSection[] = [
    { id: 'inbox', label: 'Approvals & Inbox', path: '/work/inbox', render: () => <InboxPage /> },
    { id: 'tasks', label: 'Task Planner', path: '/work/tasks', render: () => <TasksPage /> },
    { id: 'projects', label: 'Projects', path: '/work/projects', render: () => <ProjectsPage /> },
    { id: 'meetings', label: 'Meetings', path: '/work/meetings', render: () => <MeetingsPage /> },
    { id: 'reports', label: 'Weekly Reports', path: '/work/reports', render: () => <WeeklyReportsPage /> },
  ];
  return <WorkspaceHub hubLabel="Work & Inbox" sections={sections} activeId={section} />;
}

function GrowthHub() {
  const { section = 'sales' } = useParams();
  const sections: HubSection[] = [
    { id: 'sales', label: 'Sales CRM', path: '/growth/sales', render: () => <SalesPage /> },
    { id: 'campaigns', label: 'Email Campaigns', path: '/growth/campaigns', render: () => <CampaignsPage /> },
    { id: 'directory', label: 'Directory', path: '/growth/directory', render: () => <DirectoryPage /> },
    { id: 'marketing', label: 'Marketing', path: '/growth/marketing', render: () => <MarketingPage /> },
    { id: 'studio', label: 'Content Studio', path: '/growth/studio', render: () => <StudioPage /> },
  ];
  return <WorkspaceHub hubLabel="Sales & Outreach" sections={sections} activeId={section} />;
}

function CapitalHub() {
  const { section = 'fundraising' } = useParams();
  const sections: HubSection[] = [
    { id: 'fundraising', label: 'Fundraising & Investors', path: '/capital/fundraising', render: () => <FundraisingPage /> },
    { id: 'grants', label: 'Grants', path: '/capital/grants', render: () => <GrantsPage /> },
    { id: 'papers', label: 'Prepared Papers', path: '/capital/papers', render: () => <PapersPage /> },
  ];
  return <WorkspaceHub hubLabel="Fundraising & Grants" sections={sections} activeId={section} />;
}

function MoneyHub() {
  const { section = 'finance' } = useParams();
  const sections: HubSection[] = [
    { id: 'finance', label: 'Finance & Runway', path: '/money/finance', render: () => <FinancePage /> },
    { id: 'banking', label: 'Banking', path: '/money/banking', render: () => <BankingPage /> },
    { id: 'spending', label: 'Spending & Bills', path: '/money/spending', render: () => <SpendingPage /> },
    { id: 'tax', label: 'GST & TDS', path: '/money/tax', render: () => <TaxPage /> },
    { id: 'compliance', label: 'Compliance', path: '/money/compliance', render: () => <CompliancePage /> },
    { id: 'erp', label: 'ERPNext', path: '/money/erp', render: () => <ErpPage /> },
  ];
  return <WorkspaceHub hubLabel="Finance & Tax" sections={sections} activeId={section} />;
}

function AutomationHub() {
  const { section = 'agents' } = useParams();
  const sections: HubSection[] = [
    { id: 'agents', label: 'AI Agents & CFO', path: '/automation/agents', render: () => <AgentsPage /> },
    { id: 'jobs', label: 'Scheduled Jobs & Rules', path: '/automation/jobs', render: () => <AutomationsPage /> },
    { id: 'skills', label: 'Skills', path: '/automation/skills', render: () => <SkillsPage /> },
  ];
  return <WorkspaceHub hubLabel="AI & Automation" sections={sections} activeId={section} />;
}

function SystemHub() {
  const { section = 'settings' } = useParams();
  const sections: HubSection[] = [
    { id: 'settings', label: 'Credentials & Readiness', path: '/system/settings', render: () => <SettingsPage /> },
    { id: 'company', label: 'Company Profile', path: '/system/company', render: () => <CompanyPage /> },
    { id: 'documents', label: 'Documents', path: '/system/documents', render: () => <DocumentsPage /> },
    { id: 'team', label: 'Teams', path: '/system/team', render: () => <TeamPage /> },
    { id: 'admin', label: 'Admin & Audit', path: '/system/admin', render: () => <AdminPage /> },
    { id: 'account', label: 'My Account', path: '/system/account', render: () => <AccountPage /> },
  ];
  return <WorkspaceHub hubLabel="Settings & Admin" sections={sections} activeId={section} />;
}

function AuthenticatedRoutes() {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center bg-[var(--canvas)]">
        <div className="space-y-3 w-64">
          <div className="skeleton h-5 w-40 mx-auto" />
          <div className="skeleton h-3 w-56 mx-auto" />
        </div>
      </div>
    );
  }

  if (!user) return <LoginGate />;

  if (user.must_add_second_step) {
    return (
      <AppShell>
        <AccountPage />
      </AppShell>
    );
  }

  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewPage />} />

        {/* 6 Unified Workflow Hubs */}
        <Route path="/work" element={<Navigate to="/work/inbox" replace />} />
        <Route path="/work/:section/*" element={<WorkHub />} />

        <Route path="/growth" element={<Navigate to="/growth/sales" replace />} />
        <Route path="/growth/:section/*" element={<GrowthHub />} />

        <Route path="/capital" element={<Navigate to="/capital/fundraising" replace />} />
        <Route path="/capital/:section/*" element={<CapitalHub />} />

        <Route path="/money" element={<Navigate to="/money/finance" replace />} />
        <Route path="/money/:section/*" element={<MoneyHub />} />

        <Route path="/automation" element={<Navigate to="/automation/agents" replace />} />
        <Route path="/automation/:section/*" element={<AutomationHub />} />

        <Route path="/system" element={<Navigate to="/system/settings" replace />} />
        <Route path="/system/:section/*" element={<SystemHub />} />

        {/* Backwards-compatible deep links */}
        <Route path="/inbox/*" element={<Navigate to="/work/inbox" replace />} />
        <Route path="/tasks/*" element={<Navigate to="/work/tasks" replace />} />
        <Route path="/projects/*" element={<Navigate to="/work/projects" replace />} />
        <Route path="/meetings/*" element={<Navigate to="/work/meetings" replace />} />
        <Route path="/weekly/*" element={<Navigate to="/work/reports" replace />} />
        <Route path="/sales/*" element={<Navigate to="/growth/sales" replace />} />
        <Route path="/campaigns/*" element={<Navigate to="/growth/campaigns" replace />} />
        <Route path="/directory/*" element={<Navigate to="/growth/directory" replace />} />
        <Route path="/marketing/*" element={<Navigate to="/growth/marketing" replace />} />
        <Route path="/studio/*" element={<Navigate to="/growth/studio" replace />} />
        <Route path="/fundraising/*" element={<Navigate to="/capital/fundraising" replace />} />
        <Route path="/grants/*" element={<Navigate to="/capital/grants" replace />} />
        <Route path="/papers/*" element={<Navigate to="/capital/papers" replace />} />
        <Route path="/finance/*" element={<Navigate to="/money/finance" replace />} />
        <Route path="/banking/*" element={<Navigate to="/money/banking" replace />} />
        <Route path="/spending/*" element={<Navigate to="/money/spending" replace />} />
        <Route path="/tax/*" element={<Navigate to="/money/tax" replace />} />
        <Route path="/compliance/*" element={<Navigate to="/money/compliance" replace />} />
        <Route path="/erp/*" element={<Navigate to="/money/erp" replace />} />
        <Route path="/agents/*" element={<Navigate to="/automation/agents" replace />} />
        <Route path="/automations/*" element={<Navigate to="/automation/jobs" replace />} />
        <Route path="/skills/*" element={<Navigate to="/automation/skills" replace />} />
        <Route path="/settings/*" element={<Navigate to="/system/settings" replace />} />
        <Route path="/company/*" element={<Navigate to="/system/company" replace />} />
        <Route path="/documents/*" element={<Navigate to="/system/documents" replace />} />
        <Route path="/team/*" element={<Navigate to="/system/team" replace />} />
        <Route path="/admin/*" element={<Navigate to="/system/admin" replace />} />
        <Route path="/account/*" element={<Navigate to="/system/account" replace />} />

        <Route path="*" element={<Navigate to="/overview" replace />} />
      </Routes>
    </AppShell>
  );
}

export function App() {
  return (
    <BrowserRouter basename="/app">
      <AuthenticatedRoutes />
    </BrowserRouter>
  );
}
