import { useMemo, useState, type FormEvent } from 'react'
import { Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Bell, BriefcaseBusiness, Building2, ClipboardCheck,
  FileClock, FileText, Gauge, LogOut, Menu, Search, ShieldCheck,
  Users, X,
} from 'lucide-react'
import { api, ApiError, storeAccessToken } from './lib/api'
import type { User } from './lib/types'
import { ErrorState, LoadingState } from './components/ui'
import {
  AcceptInvitationPage, AuditPage, ChecklistItemsPage, ChecklistPage, CustomersPage, DashboardPage, HistoryPage,
  DemoPage, LoginPage, ReportsPage, RfqCreatePage, RfqDetailPage, RfqListPage, SettingsPage, SignupPage,
} from './pages'

const navigation = [
  { label: 'Dashboard', to: '/', icon: Gauge },
  { label: 'RFQ Workspace', to: '/rfqs', icon: BriefcaseBusiness },
  { label: 'Customers', to: '/customers', icon: Building2 },
  { label: 'Historical Quotes', to: '/history', icon: FileClock },
  { label: 'Checklists & Rules', to: '/checklists', icon: ClipboardCheck },
  { label: 'Reports & Exports', to: '/reports', icon: FileText },
]

function AuthGate() {
  const { data: user, isLoading, error, refetch } = useQuery({
    queryKey: ['auth', 'me'],
    queryFn: ({ signal }) => api.get<User>('/auth/me', signal),
  })
  const location = useLocation()
  if (isLoading) return <LoadingState label="Checking your session…" />
  if (error instanceof ApiError && error.status === 401) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />
  }
  if (error) return <main className="auth-error"><ErrorState error={error} onRetry={() => void refetch()} /></main>
  if (!user) return <Navigate to="/login" replace />
  return <AppShell user={user} />
}

function AdminGate() {
  const { data: user } = useQuery<User>({ queryKey: ['auth', 'me'], queryFn: () => api.get<User>('/auth/me') })
  if (!user || !['org_admin', 'manager'].includes(user.role ?? '')) {
    return <main className="auth-error"><div className="state-box state-error" role="alert">This page is available to organisation admins and managers.</div></main>
  }
  return <Outlet />
}

function AppShell({ user }: { user: User }) {
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [search, setSearch] = useState('')
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  const processingQuery = useQuery({
    queryKey: ['processing', 'active'],
    queryFn: ({ signal }) => api.get<Array<{ id: string; status: string }> | { items?: Array<{ id: string; status: string }>; total?: number }>('/processing/jobs?status=queued,processing&limit=1', signal),
    refetchInterval: 30000,
    retry: false,
  })
  const notificationQuery = useQuery({
    queryKey: ['notifications', 'unread'],
    queryFn: ({ signal }) => api.get<{ unread_count?: number }>('/notifications/unread-count', signal),
    retry: false,
  })
  const hasAdminRole = ['org_admin', 'manager'].includes(user.role ?? '')
  const displayName = user.full_name ?? user.name ?? user.email
  const organisation = user.organisation?.name ?? user.organisation_name ?? 'Organisation'
  const activeJobs = Array.isArray(processingQuery.data)
    ? processingQuery.data.length
    : processingQuery.data?.total ?? processingQuery.data?.items?.length ?? 0

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const value = search.trim()
    navigate(value ? `/rfqs?search=${encodeURIComponent(value)}` : '/rfqs')
  }

  function logout() {
    void api.post('/auth/logout').catch(() => undefined).finally(() => {
      storeAccessToken(null)
      window.location.assign('/login')
    })
  }

  async function selectOrganisation(organisationId: string) {
    try {
      const result = await api.post<{ access_token: string }>('/auth/select-organisation', { organisation_id: organisationId })
      storeAccessToken(result.access_token)
      queryClient.clear()
      window.location.assign('/')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Could not switch organisation.')
    }
  }

  const pageTitle = useMemo(() => {
    if (location.pathname.startsWith('/rfqs/')) return 'RFQ Workspace'
    return navigation.find((item) => item.to === location.pathname)?.label ?? 'Workspace'
  }, [location.pathname])

  return <div className="app-shell">
    <aside className={`sidebar ${sidebarOpen ? 'sidebar-open' : ''}`}>
      <div className="brand">
        <div className="brand-mark">RQ</div>
        <div><strong>RFQ Desk</strong><small>Quotation workspace</small></div>
        <button className="icon-button mobile-close" aria-label="Close navigation" onClick={() => setSidebarOpen(false)}><X size={18} /></button>
      </div>
      <OrganisationSwitcher currentName={organisation} currentId={user.organisation?.id} onSelect={selectOrganisation} />
      <nav className="main-nav" aria-label="Main navigation">
        <span className="nav-caption">WORKSPACE</span>
        {navigation.map(({ label, to, icon: Icon }) => <NavLink key={to} to={to} end={to === '/'} onClick={() => setSidebarOpen(false)} className={({ isActive }) => `nav-link ${isActive ? 'nav-active' : ''}`}>
          <Icon size={17} strokeWidth={1.8} /><span>{label}</span>
        </NavLink>)}
        <span className="nav-caption nav-caption-admin">ADMINISTRATION</span>
        {hasAdminRole && <NavLink to="/settings" onClick={() => setSidebarOpen(false)} className={({ isActive }) => `nav-link ${isActive ? 'nav-active' : ''}`}>
          <Users size={17} strokeWidth={1.8} /><span>Users &amp; Settings</span>
        </NavLink>}
      </nav>
      <div className="sidebar-bottom">
        <div className="secure-note"><ShieldCheck size={16} /><span>Private organisation workspace</span></div>
        <div className="user-card">
          <div className="user-avatar">{displayName.slice(0, 1).toUpperCase()}</div>
          <div className="user-info"><strong>{displayName}</strong><small>{(user.role ?? 'member').replaceAll('_', ' ')}</small></div>
          <button className="icon-button" aria-label="Sign out" title="Sign out" onClick={logout}><LogOut size={16} /></button>
        </div>
      </div>
    </aside>
    {sidebarOpen && <button className="sidebar-scrim" aria-label="Close navigation" onClick={() => setSidebarOpen(false)} />}
    <div className="workspace">
      <header className="topbar">
        <button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setSidebarOpen(true)}><Menu size={19} /></button>
        <div className="crumb-title"><span>Workspace</span><b>/</b><strong>{pageTitle}</strong></div>
        <form className="global-search" role="search" onSubmit={submitSearch}>
          <Search size={16} />
          <input aria-label="Search RFQs" placeholder="Search RFQ reference or customer" value={search} onChange={(event) => setSearch(event.target.value)} />
          <kbd>Enter</kbd>
        </form>
        <div className="topbar-tools">
          <button className="processing-chip" title={processingQuery.isError ? 'Processing queue status unavailable' : `${activeJobs} active processing jobs`} onClick={() => navigate('/reports?tab=processing')}>
            <span className={`pulse-dot ${processingQuery.isError ? 'dot-muted' : ''}`} />{processingQuery.isError ? 'Queue status' : `${activeJobs} processing`}
          </button>
          <button className="icon-button notification-button" aria-label="Notifications" title={notificationQuery.isError ? 'Notifications unavailable' : `${notificationQuery.data?.unread_count ?? 0} unread notifications`} onClick={() => navigate('/reports?tab=notifications')}>
            <Bell size={17} />{(notificationQuery.data?.unread_count ?? 0) > 0 && <span className="notification-dot" />}
          </button>
          <div className="top-user"><span>{displayName.slice(0, 1).toUpperCase()}</span><strong>{displayName}</strong></div>
        </div>
      </header>
      <main className="main-content"><Outlet /></main>
    </div>
  </div>
}

function OrganisationSwitcher({ currentName, currentId, onSelect }: {
  currentName: string
  currentId?: string
  onSelect: (id: string) => void
}) {
  const organisations = useQuery({
    queryKey: ['auth', 'organisations'],
    queryFn: ({ signal }) => api.get<Array<{ id: string; name: string }>>('/auth/organisations', signal),
  })
  return <label className="org-switcher" title="Select organisation">
    <span className="org-avatar">{currentName.slice(0, 1).toUpperCase()}</span>
    <select aria-label="Select organisation" value={currentId ?? ''} disabled={organisations.isLoading || !organisations.data?.length} onChange={(event) => onSelect(event.target.value)}>
      {organisations.data?.map((organisation) => <option key={organisation.id} value={organisation.id}>{organisation.name}</option>)}
      {!organisations.data?.length && <option value="">{currentName}</option>}
    </select>
  </label>
}

export default function App() {
  return <Routes>
    <Route path="/demo" element={<DemoPage />} />
    <Route path="/login" element={<LoginPage />} />
    <Route path="/signup" element={<SignupPage />} />
    <Route path="/accept-invitation" element={<AcceptInvitationPage />} />
    <Route element={<AuthGate />}>
      <Route path="/" element={<DashboardPage />} />
      <Route path="/rfqs" element={<RfqListPage />} />
      <Route path="/rfqs/new" element={<RfqCreatePage />} />
      <Route path="/rfqs/:id/:section?" element={<RfqDetailPage />} />
      <Route path="/customers" element={<CustomersPage />} />
      <Route path="/history" element={<HistoryPage />} />
      <Route path="/checklists" element={<ChecklistPage />} />
      <Route path="/checklists/:templateId" element={<ChecklistItemsPage />} />
      <Route path="/reports" element={<ReportsPage />} />
      <Route path="/reports/audit" element={<AuditPage />} />
      <Route element={<AdminGate />}>
        <Route path="/settings" element={<SettingsPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Route>
  </Routes>
}
