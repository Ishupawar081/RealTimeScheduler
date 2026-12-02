import { useCallback, useEffect, useState } from 'react'
import { api, getToken, setToken } from './api'
import { AppProvider, Btn, Card, Input, useApp } from './ui'
import { BookingsPage, BookSeatPage, ExchangePage, GpuPage, NotificationsPage, OffersPage, RequestsPage, SlotsPage, TeamsPage, TimetablePage } from './student'
import { AlertsPage, AnalyticsPage, AuditPage, GpuAdminPage, LabsPage, MonitorPage, OverviewPage, PolicyPage, RoundsPage, SchedulerPage, SimulatorPage, StudentsPage } from './admin'


const EVENTS = ['allocation_result', 'booking_cancelled', 'booking_confirmed', 'waitlist_offer', 'offer_expired', 'exchange_proposed', 'exchange_executed',
  'exchange_rejected', 'exchange_cancelled', 'exchange_expired', 'team_invite', 'team_allocation_result', 'team_booking_confirmed', 'attendance_reminder',
  'booking_at_risk', 'booking_released', 'gpu_job_succeeded', 'gpu_job_failed', 'gpu_job_timeout', 'gpu_job_cancelled', 'gpu_job_requeued',
  'exception_approved', 'exception_rejected']

const STUDENT_GROUPS = [
  { label: 'BOOK A SESSION', items: [['slots', 'Fair queue', '◷'], ['seat', 'Book a seat', '▦'], ['bookings', 'Bookings', '✓'], ['requests', 'My requests', '☰'], ['offers', 'Offers', '✉']] },
  { label: 'COLLABORATE', items: [['teams', 'TeamSync', '♧'], ['exchange', 'Exchange', '⇄']] },
  { label: 'COMPUTE', items: [['gpu', 'GPU training', '⚡']] },
  { label: 'YOUR PROFILE', items: [['timetable', 'Timetable', '▤'], ['notes', 'Notifications', '♢']] },
]
const ADMIN_GROUPS = [
  { label: 'OPERATIONS', items: [['overview', 'Overview', '⌂'], ['scheduler', 'Auto allocation', '⟳'], ['rounds', 'Allocation rounds', '◷'], ['monitor', 'Queues & bookings', '☷'], ['alerts', 'Alerts', '⚠']] },
  { label: 'RESOURCES', items: [['labs', 'Labs & slots', '▦'], ['gpuadmin', 'GPU cluster', '⚡'], ['students', 'Students & teams', '☺']] },
  { label: 'POLICY & INSIGHTS', items: [['policy', 'Fairness policy', '⚖'], ['analytics', 'Analytics', '▥'], ['sim', 'Simulator', '∿'], ['audit', 'Audit history', '▤']] },
]
const PAGE_INFO = {
  slots: ['Fair queue', 'Rank slots for the next allocation round. Students who missed out recently are prioritised; a seat is assigned automatically.'],
  seat: ['Book a seat', 'Pick a laboratory, a time slot and a physical seat on the live seat map.'],
  requests: ['Your request queue', 'Follow request outcomes and see why the scheduler made each decision.'],
  bookings: ['Your bookings', 'Upcoming sessions with seat numbers, check-in, cancellations and attendance.'],
  offers: ['Waitlist offers', 'Respond to offers before their acceptance window closes.'],
  teams: ['TeamSync', 'Book as a team: consecutive time slots, or adjacent seats in one session — two separate workflows.'],
  timetable: ['Your timetable', 'Add lectures, exams or unavailable periods so recommendations avoid conflicts.'],
  exchange: ['FlexiSlot exchange', 'Swap bookings directly or through a circular exchange. Every participant must consent.'],
  gpu: ['GPU training', 'Run training jobs in the background on the lab GPUs; follow progress and logs live.'],
  notes: ['Notifications', 'Live updates from allocation rounds, offers, bookings, exchanges and jobs.'],
  overview: ['Admin overview', 'Monitor system health, alerts, queues, lab capacity and allocation activity.'],
  scheduler: ['Automatic allocation', 'Turn periodic allocation on or off, change the interval, pause, run now and inspect every execution.'],
  labs: ['Labs & slots', 'Manage labs, physical seat layouts, equipment, time slots and capacity.'],
  rounds: ['Allocation rounds', 'Create rounds and execute allocation when ready.'],
  policy: ['Scheduling policy', 'Fairness weights, booking limits, cancellation deadlines, team, exchange and GPU rules.'],
  monitor: ['Queues & bookings', 'Fairness queue, requests, bookings, team bookings, exchanges, exceptional requests and attendance.'],
  students: ['Students & teams', 'Accounts, fairness history, bookings and teams.'],
  gpuadmin: ['GPU cluster', 'Devices, pools, maintenance and every training job.'],
  analytics: ['Analytics', 'Live utilisation, allocation success, fairness (Jain), waiting time and cancellations.'],
  alerts: ['Alerts', 'Failed allocation runs, resource conflicts, lost GPU runners and worker errors.'],
  sim: ['Fairness simulator', 'Compare scheduling policies using a reproducible simulated workload.'],
  audit: ['Audit history', 'Review recorded actions for transparency and recovery.'],
}

function AuthView({ onAuth }) {
  const { toast } = useApp()
  const [f, setF] = useState({ email: '', password: '', name: '' })
  const [busy, setBusy] = useState(false)
  const go = async (action) => {
    if (busy) return
    setBusy(true)
    try {
      const r = action === 'login'
        ? await api('/auth/login', 'POST', { email: f.email, password: f.password })
        : await api('/auth/register', 'POST', { email: f.email, password: f.password, name: f.name || f.email.split('@')[0] || 'Student' })
      setToken(r.token); onAuth()
    } catch (e) { toast(e.message, true) } finally { setBusy(false) }
  }
  return (
    <div className="auth-layout">
      <section className="auth-story">
        <div className="brand-mark">R<span>S</span></div>
        <div className="eyebrow">FAIR ACCESS · SMART ALLOCATION</div>
        <h1>Lab time,<br/><em>fairly allocated.</em></h1>
        <p>RealTimeScheduler helps students find, request and share lab seats and GPUs—while prioritizing fairness, not just speed.</p>
        <div className="auth-pill-row"><span>✦ Fairness-aware</span><span>▦ Seat maps</span><span>⇄ Exchanges</span><span>⚡ GPU jobs</span></div>
        <div className="auth-story-foot">UNIVERSITY LAB RESOURCE SCHEDULING</div>
      </section>
      <section className="auth-form-wrap">
        <Card className="auth-card">
          <div className="eyebrow">WELCOME TO REALTIMESCHEDULER</div>
          <h2>Sign in or create an account</h2>
          <p className="form-hint">Students can register here. Administrators use the configured admin account.</p>
          <form onSubmit={(e) => { e.preventDefault(); go('login') }}>
            <label className="form-label">University email<Input className="w-full" placeholder="you@university.edu" aria-label="email" type="email" autoComplete="username" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })}/></label>
            <label className="form-label">Password<Input className="w-full" type="password" placeholder="At least 8 characters" aria-label="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })}/></label>
            <label className="form-label">Full name <span className="muted" style={{ fontWeight: 400 }}>(only needed to register)</span><Input className="w-full" placeholder="Your name" aria-label="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })}/></label>
            <div className="auth-actions">
              <Btn type="submit" disabled={busy}>Log in</Btn>
              <Btn alt type="button" disabled={busy} onClick={() => go('register')}>Register</Btn>
            </div>
          </form>
          <p className="auth-note">Registering creates a student account with the email, password and name above.</p>
        </Card>
      </section>
    </div>
  )
}


function Shell() {
  const { toast, bump, refreshKey } = useApp()
  const [me, setMe] = useState(null)
  const [booted, setBooted] = useState(false)
  const [tab, setTab] = useState(null)
  const [mobileNav, setMobileNav] = useState(false)
  const [unread, setUnread] = useState(0)
  const [live, setLive] = useState(false)

  const loadMe = useCallback(async () => {
    if (!getToken()) { setMe(null); setBooted(true); return }
    try { const m = await api('/auth/me'); setMe(m); setTab((t) => t || (m.role === 'admin' ? 'overview' : 'slots')) }
    catch { setToken(null); setMe(null) }
    setBooted(true)
  }, [])
  useEffect(() => { loadMe() }, [loadMe])

  useEffect(() => {
    if (!me || typeof EventSource === 'undefined') return
    const es = new EventSource('/api/events/stream?token=' + getToken())
    es.onopen = () => setLive(true)
    es.onerror = () => setLive(false)
    EVENTS.forEach((t) => es.addEventListener(t, (e) => { try { toast(JSON.parse(e.data).message) } catch { /* ignore */ } bump() }))
    return () => es.close()
  }, [me, toast, bump])

  useEffect(() => {
    if (!me || me.role === 'admin') return
    api('/notifications/unread').then((r) => setUnread(r.unread)).catch(() => {})
  }, [me, refreshKey, tab])

  if (!booted) return <div className="boot-screen"><div className="brand-mark">R<span>S</span></div><p>Preparing your workspace…</p></div>
  const admin = me && me.role === 'admin'
  const groups = admin ? ADMIN_GROUPS : STUDENT_GROUPS
  const go = (k) => { setTab(k); setMobileNav(false) }
  const pages = {
    slots: <SlotsPage />, seat: <BookSeatPage />, requests: <RequestsPage />, bookings: <BookingsPage />, offers: me && <OffersPage me={me} reloadMe={loadMe} />,
    teams: me && <TeamsPage me={me} />, timetable: <TimetablePage />, exchange: <ExchangePage />, notes: <NotificationsPage />, gpu: <GpuPage />,
    overview: <OverviewPage go={go} />, scheduler: <SchedulerPage />, labs: <LabsPage />, rounds: <RoundsPage />, policy: <PolicyPage />, monitor: <MonitorPage />,
    students: <StudentsPage />, gpuadmin: <GpuAdminPage />, analytics: <AnalyticsPage />, alerts: <AlertsPage />, sim: <SimulatorPage />, audit: <AuditPage />,
  }
  const info = PAGE_INFO[tab] || ['', '']
  const renderNav = () => groups.map((group) => <div className="nav-group" key={group.label}><div className="nav-label">{group.label}</div>{group.items.map(([key, label, icon]) => <button key={key} className={`nav-item ${tab === key ? 'active' : ''}`} onClick={() => go(key)}><span className="nav-icon">{icon}</span><span>{label}</span>{key === 'notes' && unread > 0 ? <span className="unread-pill" aria-label="unread notifications">{unread}</span> : tab === key && <span className="nav-current"/>}</button>)}</div>)
  return me ? (
    <div className="app-shell">
      <aside className={`sidebar ${mobileNav ? 'open' : ''}`}>
        <div className="sidebar-brand"><div className="brand-mark small">R<span>S</span></div><div><b>RealTime</b><strong>Scheduler</strong></div></div>
        <div className="workspace-chip"><span className="workspace-dot"/><div><b>{admin ? 'Admin workspace' : 'Student workspace'}</b><small>{admin ? 'System control center' : 'Lab access portal'}</small></div></div>
        <nav className="sidebar-nav" aria-label="sections">{renderNav()}</nav>
        <div className="sidebar-bottom"><div className="sidebar-help"><b>Fair by design</b><p>Allocation is guided by request history and transparent scheduling rules.</p></div><div className="profile-mini"><div className="avatar">{(me.name || me.email || 'U').slice(0,1).toUpperCase()}</div><div className="profile-copy"><b>{me.name || me.email.split('@')[0]}</b><small>{me.role}</small></div><button className="logout-icon" title="Log out" aria-label="Log out" onClick={() => { setToken(null); setMe(null); setTab(null) }}>↪</button></div></div>
      </aside>
      <div className="main-shell">
        <header className="topbar"><button className="mobile-menu" onClick={() => setMobileNav(!mobileNav)} aria-label="Toggle navigation">☰</button><div className="breadcrumb"><span>Workspace</span><b>/</b><strong>{info[0]}</strong></div><div className="topbar-right"><span className="live-badge" title={live ? 'connected to live updates' : 'reconnecting…'}><i style={live ? {} : { background: '#c99a2e' }}/> {live ? 'Live updates' : 'Connecting'}</span><span className="role-badge">{admin ? 'ADMIN' : 'STUDENT'}</span></div></header>
        <main className="main-content"><div className="page-heading"><div><div className="eyebrow">{admin ? 'CONTROL CENTER' : 'STUDENT PORTAL'}</div><h1>{info[0]}</h1><p>{info[1]}</p></div><div className="page-heading-mark">{admin ? '⚙' : '✦'}</div></div>{pages[tab]}</main>
        <footer className="app-footer"><span>RealTimeScheduler <b>•</b> Fairness-aware lab allocation</span><span>PostgreSQL source of truth · Redis optional</span></footer>
      </div>
      {mobileNav && <button className="nav-scrim" onClick={() => setMobileNav(false)} aria-label="Close navigation"/>}
    </div>
  ) : <AuthView onAuth={loadMe}/>
}


export default function App() {
  return <AppProvider><Shell /></AppProvider>
}
