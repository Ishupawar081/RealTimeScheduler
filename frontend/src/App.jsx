import { useCallback, useEffect, useState } from 'react'
import { api, getToken, setToken } from './api'
import { AppProvider, Btn, Card, Input, Row, useApp } from './ui'
import { BookingsPage, ExchangePage, NotificationsPage, OffersPage, RequestsPage, SlotsPage, TeamsPage, TimetablePage } from './student'
import { AuditPage, LabsPage, MonitorPage, OverviewPage, PolicyPage, RoundsPage, SimulatorPage } from './admin'


const EVENTS = ['allocation_result', 'booking_cancelled', 'waitlist_offer', 'offer_expired', 'exchange_proposed', 'exchange_executed', 'team_invite',
  'team_allocation_result', 'attendance_reminder', 'booking_at_risk', 'booking_released']

const STUDENT_GROUPS = [
  { label: 'BOOK A SESSION', items: [['slots', 'Slots & request', '▦'], ['requests', 'My requests', '◷'], ['bookings', 'Bookings', '✓']] },
  { label: 'COLLABORATE', items: [['teams', 'Teams', '♧'], ['exchange', 'Exchange', '⇄']] },
  { label: 'YOUR PROFILE', items: [['timetable', 'Timetable', '▤'], ['notes', 'Notifications', '♢']] },
]
const ADMIN_GROUPS = [
  { label: 'OPERATIONS', items: [['overview', 'Overview', '⌂'], ['labs', 'Labs & slots', '▦'], ['rounds', 'Allocation rounds', '◷'], ['monitor', 'Queues & bookings', '☷']] },
  { label: 'POLICY & INSIGHTS', items: [['policy', 'Fairness policy', '⚖'], ['sim', 'Simulator', '▥'], ['audit', 'Audit history', '▤']] },
]
const PAGE_INFO = {
  slots: ['Find a lab slot', 'Choose available slots in ranked order. Your fairness history helps the scheduler prioritize allocation.'],
  requests: ['Your request queue', 'Follow request outcomes and see why the scheduler made each decision.'],
  bookings: ['Your bookings', 'Review confirmed sessions, cancellations and attendance status.'],
  offers: ['Waitlist offers', 'Respond to offers before their acceptance window closes.'],
  teams: ['TeamSync', 'Organize collaborators and submit coordinated multi-seat lab requests.'],
  timetable: ['Your timetable', 'Add lectures, exams or unavailable periods so recommendations avoid conflicts.'],
  exchange: ['FlexiSlot exchange', 'Explore compatible booking swaps. Exchanges require participant consent.'],
  notes: ['Notifications', 'Live updates from allocation rounds, offers, bookings and exchanges.'],
  overview: ['Admin overview', 'Monitor system health, queues, lab capacity and allocation activity.'],
  labs: ['Labs & slots', 'Manage labs, equipment, slot capacity and availability.'],
  rounds: ['Allocation rounds', 'Create rounds and execute allocation when ready.'],
  policy: ['Fairness policy', 'Configure priority policy, quota, waiting protection and workflow rules.'],
  monitor: ['Queues & bookings', 'Inspect requests, confirmed bookings, team requests and exchange activity.'],
  sim: ['Fairness simulator', 'Compare scheduling policies using a reproducible simulated workload.'],
  audit: ['Audit history', 'Review recorded actions for transparency and recovery.'],
}

function AuthView({ onAuth }) {
  const { toast } = useApp()
  const [f, setF] = useState({ email: '', password: '', name: '' })
  const [mode, setMode] = useState('login')
  const go = async (actionMode = mode) => {
    try {
      setMode(actionMode)
      const path = actionMode === 'login' ? '/auth/login' : '/auth/register'
      const r = await api(path, 'POST', { email: f.email, password: f.password, name: f.name || 'Student' })
      setToken(r.token); onAuth()
    } catch (e) { toast(e.message, true) }
  }
  return (
    <div className="auth-layout">
      <section className="auth-story">
        <div className="brand-mark">R<span>S</span></div>
        <div className="eyebrow">FAIR ACCESS · SMART ALLOCATION</div>
        <h1>Lab time,<br/><em>fairly allocated.</em></h1>
        <p>RealTimeScheduler helps students find, request and share lab resources—while prioritizing fairness, not just speed.</p>
        <div className="auth-pill-row"><span>✦ Fairness-aware</span><span>⌁ Live status</span><span>⇄ Collaborative</span></div>
        <div className="auth-story-foot">UNIVERSITY LAB RESOURCE SCHEDULING</div>
      </section>
      <section className="auth-form-wrap">
        <Card className="auth-card">
          <div className="eyebrow">WELCOME TO REALTIMESCHEDULER</div>
          <h2>{mode === 'login' ? 'Sign in to your workspace' : 'Create your student account'}</h2>
          <p className="form-hint">Use your university account credentials to continue.</p>
          <div className="auth-switch"><button className={mode === 'login' ? 'selected' : ''} onClick={() => go('login')}>Sign in</button><button className={mode === 'register' ? 'selected' : ''} onClick={() => go('register')}>Register</button></div>
          <label className="form-label">Full name (for registration)<Input className="w-full" placeholder="Your name" aria-label="name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })}/></label>
          <label className="form-label">University email<Input className="w-full" placeholder="you@university.edu" aria-label="email" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })}/></label>
          <label className="form-label">Password<Input className="w-full" type="password" placeholder="At least 8 characters" aria-label="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })}/></label>
          <Btn className="auth-submit" onClick={() => go(mode)}>{mode === 'login' ? 'Log in' : 'Register'}</Btn>
          <p className="auth-note">Administrators sign in using the configured admin account. Student accounts can be registered here.</p>
        </Card>
      </section>
    </div>
  )
}


function Shell() {
  const { toast, bump } = useApp()
  const [me, setMe] = useState(null)
  const [booted, setBooted] = useState(false)
  const [tab, setTab] = useState(null)
  const [mobileNav, setMobileNav] = useState(false)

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
    EVENTS.forEach((t) => es.addEventListener(t, (e) => { try { toast(JSON.parse(e.data).message) } catch { /* ignore */ } bump() }))
    return () => es.close()
  }, [me, toast, bump])

  if (!booted) return <div className="boot-screen"><div className="brand-mark">R<span>S</span></div><p>Preparing your workspace…</p></div>
  const admin = me && me.role === 'admin'
  const groups = admin ? ADMIN_GROUPS : STUDENT_GROUPS
  const pages = {
    slots: <SlotsPage />, requests: <RequestsPage />, bookings: <BookingsPage />, offers: me && <OffersPage me={me} reloadMe={loadMe} />,
    teams: me && <TeamsPage me={me} />, timetable: <TimetablePage />, exchange: <ExchangePage />, notes: <NotificationsPage />,
    overview: <OverviewPage />, labs: <LabsPage />, rounds: <RoundsPage />, policy: <PolicyPage />, monitor: <MonitorPage />, sim: <SimulatorPage />, audit: <AuditPage />,
  }
  const info = PAGE_INFO[tab] || ['', '']
  const renderNav = () => groups.map((group) => <div className="nav-group" key={group.label}><div className="nav-label">{group.label}</div>{group.items.map(([key, label, icon]) => <button key={key} className={`nav-item ${tab === key ? 'active' : ''}`} onClick={() => { setTab(key); setMobileNav(false) }}><span className="nav-icon">{icon}</span><span>{label}</span>{tab === key && <span className="nav-current"/>}</button>)}</div>)
  return me ? (
    <div className="app-shell">
      <aside className={`sidebar ${mobileNav ? 'open' : ''}`}>
        <div className="sidebar-brand"><div className="brand-mark small">R<span>S</span></div><div><b>RealTime</b><strong>Scheduler</strong></div></div>
        <div className="workspace-chip"><span className="workspace-dot"/><div><b>{admin ? 'Admin workspace' : 'Student workspace'}</b><small>{admin ? 'System control center' : 'Lab access portal'}</small></div></div>
        <nav className="sidebar-nav" aria-label="sections">{renderNav()}</nav>
        <div className="sidebar-bottom"><div className="sidebar-help"><b>Fair by design</b><p>Allocation is guided by request history and transparent scheduling rules.</p></div><div className="profile-mini"><div className="avatar">{(me.name || me.email || 'U').slice(0,1).toUpperCase()}</div><div className="profile-copy"><b>{me.name || me.email.split('@')[0]}</b><small>{me.role}</small></div><button className="logout-icon" title="Log out" onClick={() => { setToken(null); setMe(null); setTab(null) }}>↪</button></div></div>
      </aside>
      <div className="main-shell">
        <header className="topbar"><button className="mobile-menu" onClick={() => setMobileNav(!mobileNav)} aria-label="Toggle navigation">☰</button><div className="breadcrumb"><span>Workspace</span><b>/</b><strong>{info[0]}</strong></div><div className="topbar-right"><span className="live-badge"><i/> Live updates</span><span className="role-badge">{admin ? 'ADMIN' : 'STUDENT'}</span></div></header>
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
