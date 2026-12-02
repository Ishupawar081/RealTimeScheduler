import { useState } from 'react'
import { api, fmt, toUtcIso } from './api'
import { BarChart, Btn, Card, Input, Loading, Mute, Row, Table, Tag, Td, useAction, useData } from './ui'

export function OverviewPage() {
  const st = useData(() => api('/admin/stats'))
  const label = { students: 'Students', labs: 'Labs', open_slots: 'Open slots', waiting_requests: 'Waiting requests', confirmed_bookings: 'Confirmed bookings',
    cancelled_bookings: 'Cancelled bookings', waiting_team_requests: 'Waiting team requests', pending_offers: 'Pending offers', pending_exchanges: 'Pending exchanges',
    pending_events: 'Unprocessed events', pending_notifications: 'Notifications awaiting delivery' }
  return (
    <Loading state={st}>{(s) => (
      <div className="grid gap-4">
        <Card title="System monitoring">
          <Row>
            <Tag>database: {s.database}</Tag><Tag>redis: {s.redis}</Tag>
            <Tag>{s.current_round ? `open round #${s.current_round.number}, deadline ${fmt(s.current_round.deadline)}` : 'no open round'}</Tag>
          </Row>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-3">
            {Object.entries(label).map(([k, l]) => (
              <div key={k} className="border border-line rounded-sm p-2.5">
                <div className="font-mono text-2xl" data-testid={`stat-${k}`}>{s[k]}</div>
                <div className="text-xs text-mute">{l}</div>
              </div>
            ))}
          </div>
          <Mute className="block text-xs mt-3">A growing "unprocessed events" or "awaiting delivery" count means the background worker is down or lagging.</Mute>
        </Card>
      </div>
    )}</Loading>
  )
}

export function LabsPage() {
  const act = useAction()
  const [lab, setLab] = useState({ name: '', equipment: '' })
  const [slot, setSlot] = useState({ lab_id: '', start: '', end: '', capacity: 2 })
  const st = useData(async () => ({ labs: await api('/labs'), slots: await api('/admin/slots') }))
  return (
    <Loading state={st}>{({ labs, slots }) => (
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Labs">
          <Row>
            <Input placeholder="lab name" value={lab.name} onChange={(e) => setLab({ ...lab, name: e.target.value })} />
            <Input placeholder="equipment csv" value={lab.equipment} onChange={(e) => setLab({ ...lab, equipment: e.target.value })} />
            <Btn onClick={() => act(() => api('/admin/labs', 'POST', lab), 'Lab added')}>Add lab</Btn>
          </Row>
          <Table head={['ID', 'Lab', 'Equipment']} rows={labs.map((l) => <tr key={l.id}><Td>{l.id}</Td><Td>{l.name}</Td><Td>{l.equipment}</Td></tr>)} />
          <h3 className="font-serif font-bold mt-4 mb-1">New slot</h3>
          <Row>
            <select className="field" aria-label="slot lab" value={slot.lab_id} onChange={(e) => setSlot({ ...slot, lab_id: e.target.value })}>
              <option value="">lab…</option>{labs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
            <Input type="datetime-local" aria-label="slot start" value={slot.start} onChange={(e) => setSlot({ ...slot, start: e.target.value })} />
            <Input type="datetime-local" aria-label="slot end" value={slot.end} onChange={(e) => setSlot({ ...slot, end: e.target.value })} />
            <Input type="number" className="w-20" aria-label="capacity" value={slot.capacity} onChange={(e) => setSlot({ ...slot, capacity: +e.target.value })} />
            <Btn onClick={() => act(() => api('/admin/slots', 'POST', { lab_id: +slot.lab_id, start: toUtcIso(slot.start), end: toUtcIso(slot.end), capacity: slot.capacity }), 'Slot added')}>Add slot</Btn>
          </Row>
        </Card>
        <Card title="Slots & resource capacity">
          <Table head={['#', 'Lab', 'Start', 'Free', 'Status', '']} rows={slots.map((s) => (
            <tr key={s.id}><Td>{s.id}</Td><Td>{s.lab}</Td><Td>{fmt(s.start)}</Td><Td mono>{s.remaining}/{s.capacity}</Td><Td><Tag>{s.status}</Tag></Td>
              <Td>{s.status === 'open' && <Btn alt onClick={() => act(() => api(`/admin/slots/${s.id}/close`, 'POST'), 'Slot closed')}>Close</Btn>}</Td></tr>
          ))} />
        </Card>
      </div>
    )}</Loading>
  )
}

export function RoundsPage() {
  const act = useAction()
  const [deadline, setDeadline] = useState('')
  const st = useData(() => api('/admin/rounds'))
  return (
    <Loading state={st}>{(rounds) => (
      <Card title="Allocation rounds">
        <Row>
          <Input type="datetime-local" aria-label="deadline" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
          <Btn onClick={() => act(() => api('/admin/rounds', 'POST', { deadline: toUtcIso(deadline) }), 'Round created')}>Create round</Btn>
        </Row>
        <Mute className="block text-sm">The worker closes rounds automatically at their deadline; "Run now" triggers allocation immediately (safe to click twice: a round runs once).</Mute>
        <Table head={['ID', 'Round', 'Status', 'Deadline', 'Policy', 'Quota', '']} rows={rounds.map((r) => (
          <tr key={r.id}><Td>{r.id}</Td><Td>#{r.number}</Td><Td><Tag>{r.status}</Tag></Td><Td>{fmt(r.deadline)}</Td><Td>{r.policy}</Td><Td mono>{r.first_time_quota}</Td>
            <Td>{r.status === 'open' && <Btn onClick={() => act(() => api(`/admin/rounds/${r.id}/run`, 'POST'), (x) => `Allocated ${x.allocated} · unsuccessful ${x.unsuccessful} · team allocated ${x.team_allocated}`)}>Run now</Btn>}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

export function PolicyPage() {
  const act = useAction()
  const st = useData(() => api('/admin/policy'))
  const [edit, setEdit] = useState({})
  return (
    <Loading state={st}>{(p) => (
      <Card title="Fairness, team and availability policy">
        {Object.entries(p).map(([k, v]) => {
          const cur = k in edit ? edit[k] : v
          return (
            <Row key={k}>
              <label className="font-mono text-sm w-72" htmlFor={`p-${k}`}>{k}</label>
              {k === 'ranking_policy' ? (
                <select id={`p-${k}`} className="field" value={cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })}>
                  <option>lexicographic</option><option>numeric</option></select>
              ) : typeof v === 'boolean' ? (
                <input id={`p-${k}`} type="checkbox" checked={!!cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.checked })} />
              ) : (
                <Input id={`p-${k}`} value={cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.value === '' || isNaN(+e.target.value) ? e.target.value : +e.target.value })} />
              )}
            </Row>
          )
        })}
        <Btn disabled={!Object.keys(edit).length} onClick={() => act(async () => { await api('/admin/policy', 'PUT', edit); setEdit({}) }, 'Policy saved')}>Save</Btn>
        <Mute className="block text-xs mt-2">first_time_quota is a fraction (0–1) of free capacity. aging_threshold_rounds: 0 disables aging. offer_window_minutes: 0 allocates released slots immediately.</Mute>
      </Card>
    )}</Loading>
  )
}

export function MonitorPage() {
  const [which, setWhich] = useState('requests')
  const st = useData(() => api({ requests: '/admin/requests', bookings: '/admin/bookings', teams: '/admin/team-requests', exchanges: '/admin/exchanges' }[which]), [which])
  const heads = { requests: ['#', 'Student', 'Round', 'Status'], bookings: ['#', 'Student', 'Lab', 'Start', 'Status', 'Source', 'Attendance'],
    teams: ['#', 'Team', 'Round', 'Status', 'Block', 'Members'], exchanges: ['#', 'Kind', 'Bookings', 'Consents', 'Status', 'Reason'] }
  const row = {
    requests: (r) => [r.id, r.student_id, r.round_id, <Tag key="s">{r.status}</Tag>],
    bookings: (b) => [b.id, b.student_id, b.lab, fmt(b.start), <Tag key="s">{b.status}</Tag>, b.source, b.attendance_state],
    teams: (t) => [t.id, t.team_id, t.round_id, <Tag key="s">{t.status}</Tag>, `${t.start_slot_ids.join(',')}×${t.consecutive_slots}`, t.members.join(',')],
    exchanges: (e) => [e.id, e.kind, e.booking_ids.join('→'), e.consents.join(','), <Tag key="s">{e.status}</Tag>, e.failure_reason || ''],
  }[which]
  return (
    <Card title="Queues, bookings, team requests & exchanges">
      <Row>{[['requests', 'Request queue'], ['bookings', 'Bookings'], ['teams', 'Team bookings'], ['exchanges', 'Exchanges']].map(([k, l]) => (
        <Btn key={k} alt={which !== k} onClick={() => setWhich(k)}>{l}</Btn>))}</Row>
      <Loading state={st}>{(rows) => <Table head={heads[which]} rows={rows.map((r, i) => <tr key={i}>{row(r).map((c, j) => <Td key={j} mono={j === 0}>{c}</Td>)}</tr>)} />}</Loading>
    </Card>
  )
}

const METRICS = [['allocation_success_rate', 'Allocation success rate'], ['first_time_success_rate', 'First-time success rate'],
  ['preference_satisfaction', 'Preference satisfaction'], ['lab_utilization', 'Lab utilization'], ['jain_index', "Jain's fairness index"]]

export function SimulatorPage() {
  const act = useAction()
  const [p, setP] = useState({ n_students: 80, n_rounds: 10, slots_per_round: 10, cap_per_slot: 2, participation: 0.6, prefs_k: 3, quota: 0.2, seed: 1, aging: 0, ranking: 'lexicographic' })
  const [res, setRes] = useState(null)
  return (
    <div className="grid gap-4">
      <Card title="Fairness simulator">
        <Row>
          {Object.keys(p).filter((k) => k !== 'ranking').map((k) => (
            <label key={k} className="font-mono text-xs">{k} <Input className="w-20" aria-label={k} value={p[k]} onChange={(e) => setP({ ...p, [k]: +e.target.value })} /></label>
          ))}
          <select className="field" aria-label="ranking" value={p.ranking} onChange={(e) => setP({ ...p, ranking: e.target.value })}><option>lexicographic</option><option>numeric</option></select>
          <Btn onClick={() => act(async () => setRes(await api('/admin/simulations', 'POST', p)), 'Simulation complete')}>Run all policies</Btn>
        </Row>
        <Mute className="block text-sm">Every policy sees the identical generated dataset; the same seed always reproduces the same result.</Mute>
      </Card>
      {res && (
        <Card title={`Results (run #${res.id})`}>
          <BarChart series={res.results.map((r) => r.policy)} groups={METRICS.map(([k, label]) => ({ label, values: Object.fromEntries(res.results.map((r) => [r.policy, r[k]])) }))} />
          <Table head={['Policy', 'Avg waiting (rounds)', 'Avg unsuccessful rounds', 'Allocations per student (count: students)']} rows={res.results.map((r) => (
            <tr key={r.policy}><Td>{r.policy}</Td><Td mono>{r.avg_waiting_rounds.toFixed(2)}</Td><Td mono>{r.avg_unsuccessful_rounds.toFixed(2)}</Td><Td mono>{JSON.stringify(r.allocation_distribution)}</Td></tr>
          ))} />
        </Card>
      )}
    </div>
  )
}

export function AuditPage() {
  const st = useData(() => api('/admin/audit?limit=150'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Audit log">
        <Table head={['When', 'Actor', 'Action', 'Entity', 'Detail']} rows={rows.map((a) => (
          <tr key={a.id}><Td mono>{fmt(a.created_at)}</Td><Td>{a.actor_id ?? 'system'}</Td><Td>{a.action}</Td><Td>{a.entity} {a.entity_id ?? ''}</Td><Td mono className="text-mute">{JSON.stringify(a.detail)}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}
