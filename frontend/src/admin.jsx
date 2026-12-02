import { Fragment, useState } from 'react'
import { api, fmt, toUtcIso } from './api'
import {
  Badge, BarChart, Btn, Card, Empty, Field, Input, Loading, Mute, Note, Progress, Row, SeatMap, Select, Stat, Status, Table, Tabs, Tag, Td,
  useAction, useData, usePoll,
} from './ui'

const pct = (x) => `${Math.round((x || 0) * 1000) / 10}%`

/* ================================================================== Overview */
export function OverviewPage({ go }) {
  const st = useData(() => api('/admin/stats'))
  const alerts = useData(() => api('/admin/alerts').catch(() => []))
  const sched = useData(() => api('/admin/scheduler').catch(() => null))
  const act = useAction()
  usePoll(10000)
  const label = { students: 'Students', labs: 'Labs', open_slots: 'Open slots', waiting_requests: 'Waiting requests', confirmed_bookings: 'Confirmed bookings',
    cancelled_bookings: 'Cancelled bookings', waiting_team_requests: 'Waiting team requests', pending_offers: 'Pending offers', pending_exchanges: 'Pending exchanges',
    pending_events: 'Unprocessed events', pending_notifications: 'Notifications awaiting delivery', pending_exceptions: 'Exception requests',
    gpu_queued: 'GPU jobs queued', gpu_running: 'GPU jobs running', gpu_devices_online: 'Devices online', open_alerts: 'Open alerts' }
  return (
    <Loading state={st}>{(s) => (
      <div className="stack">
        {alerts.data && alerts.data.length > 0 && (
          <Card title={`Alerts (${alerts.data.length})`}>
            {alerts.data.slice(0, 5).map((a) => (
              <div key={a.id} className="list-card row-between">
                <div><Status s={a.severity} /> <b className="ml-1">{a.kind.replace(/_/g, ' ')}</b><div className="small">{a.message}</div><div className="small muted">{fmt(a.created_at)}</div></div>
                <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/alerts/${a.id}/ack`, 'POST'), 'Alert acknowledged')}>Acknowledge</Btn>
              </div>))}
            {alerts.data.length > 5 && <Btn alt className="btn-sm mt-2" onClick={() => go && go('alerts')}>All alerts →</Btn>}
          </Card>
        )}
        <Card title="System monitoring">
          <Row>
            <Tag>database: {s.database}</Tag><Tag>redis: {s.redis}</Tag>
            <Tag>{s.current_round ? `open round #${s.current_round.number}, deadline ${fmt(s.current_round.deadline)}` : 'no open round'}</Tag>
            {sched.data && <Badge tone={sched.data.mode === 'automatic' ? 'ok' : 'warn'}>auto allocation: {sched.data.mode} · every {sched.data.interval_minutes} min</Badge>}
          </Row>
          <div className="stat-grid mt-3">
            {Object.entries(label).filter(([k]) => s[k] !== undefined).map(([k, l]) => (
              <Stat key={k} testid={`stat-${k}`} label={l} value={s[k]} tone={k === 'open_alerts' && s[k] ? 'bad' : k === 'pending_exceptions' && s[k] ? 'warn' : undefined} />
            ))}
          </div>
          <Mute className="block text-xs mt-3">A growing "unprocessed events" or "awaiting delivery" count means the background worker is down or lagging.</Mute>
        </Card>
      </div>
    )}</Loading>
  )
}

/* ================================================================== Automatic allocation */
export function SchedulerPage() {
  const act = useAction()
  usePoll(5000)
  const st = useData(() => api('/admin/scheduler'))
  const runs = useData(() => api('/admin/scheduler/runs?limit=60'))
  const [interval, setIntervalMin] = useState('')
  const [open, setOpen] = useState(null)
  return (
    <div className="stack">
      <Loading state={st}>{(s) => (
        <div className="grid-2">
          <Card title="Automatic allocation">
            <div className="row-between">
              <label className="toggle"><input type="checkbox" aria-label="automatic allocation" checked={s.enabled} onChange={(e) => act(() => api('/admin/scheduler', 'PUT', { enabled: e.target.checked }), e.target.checked ? 'Automatic allocation ON' : 'Automatic allocation OFF')} /> Automatic allocation {s.enabled ? 'ON' : 'OFF'}</label>
              <Status s={s.mode} />
            </div>
            <dl className="kv mt-3">
              <dt>Interval</dt><dd>every {s.interval_minutes} minutes</dd>
              <dt>Next run</dt><dd>{s.enabled && !s.paused ? fmt(s.next_run_at) : '—'}</dd>
              <dt>Last run</dt><dd>{fmt(s.last_run_at) || 'never'}</dd>
              <dt>Lock</dt><dd>{s.running ? <Badge tone="info">running on {s.lock_owner}</Badge> : <Badge tone="mute">free</Badge>}</dd>
              <dt>Open round</dt><dd>{s.current_round ? `#${s.current_round.number}` : 'none'}</dd>
              <dt>Pending</dt><dd>{s.pending_requests} request(s), {s.pending_team_requests} team request(s)</dd>
            </dl>
            <Row className="mt-3">
              {s.paused ? <Btn onClick={() => act(() => api('/admin/scheduler', 'PUT', { paused: false }), 'Scheduler resumed')}>Resume</Btn>
                : <Btn alt onClick={() => act(() => api('/admin/scheduler', 'PUT', { paused: true }), 'Scheduler paused')}>Pause</Btn>}
              <Btn onClick={() => act(() => api('/admin/scheduler/run', 'POST'), (r) => `Run #${r.id}: ${r.status} · allocated ${r.allocated} · rejected ${r.rejected}`)}>Run allocation now</Btn>
            </Row>
            <Row className="mt-2">
              <Input type="number" min="1" max="1440" className="w-24" aria-label="interval minutes" placeholder={String(s.interval_minutes)} value={interval} onChange={(e) => setIntervalMin(e.target.value)} />
              <Btn alt disabled={!interval} onClick={() => act(async () => { await api('/admin/scheduler', 'PUT', { interval_minutes: +interval }); setIntervalMin('') }, 'Interval updated')}>Set interval (min)</Btn>
            </Row>
            <Note>ON: the background worker allocates the open round every interval (pending requests → capacity check → fairness ranking → seats → notifications). Paused: nothing runs automatically. OFF: only rounds whose admin deadline passes are allocated. Runs are serialized across all workers by a database lease.</Note>
          </Card>
          <Card title="Recent outcome">
            <Loading state={runs}>{(rs) => {
              const last = rs.slice(0, 20)
              const ok = last.filter((r) => r.status === 'success').length, bad = last.filter((r) => r.status === 'failed').length
              return (
                <div className="stat-grid">
                  <Stat label="Runs (last 20)" value={last.length} />
                  <Stat label="With allocations" value={ok} tone="ok" />
                  <Stat label="Failed" value={bad} tone={bad ? 'bad' : undefined} />
                  <Stat label="Allocated (last 20)" value={last.reduce((a, r) => a + r.allocated + r.team_allocated, 0)} />
                  <Stat label="Avg duration" value={`${last.length ? Math.round(last.reduce((a, r) => a + r.duration_ms, 0) / last.length) : 0} ms`} />
                </div>)
            }}</Loading>
          </Card>
        </div>
      )}</Loading>
      <Card title="Execution log">
        <Loading state={runs}>{(rs) => (
          <>
            <Table head={['#', 'Started', 'Trigger', 'Status', 'Round', 'Pending', 'Allocated', 'Rejected', 'Team ok/no', 'Failures', 'Duration', '']} rows={rs.map((r) => (
              <tr key={r.id}><Td mono>{r.id}</Td><Td className="small">{fmt(r.started_at)}</Td><Td><Badge tone="mute">{r.trigger}</Badge></Td><Td><Status s={r.status} /></Td>
                <Td mono>{r.round_id ?? ''}</Td><Td mono>{r.pending_requests}</Td><Td mono>{r.allocated}</Td><Td mono>{r.rejected}</Td><Td mono>{r.team_allocated}/{r.team_rejected}</Td>
                <Td mono>{r.failures}</Td><Td mono>{r.duration_ms} ms</Td><Td><Btn alt className="btn-sm" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? 'Hide' : 'Details'}</Btn></Td></tr>
            ))} empty="No runs recorded yet." />
            {open && (() => { const r = rs.find((x) => x.id === open); return r && <div className="logbox mt-2">{r.error ? r.error + '\n\n' : ''}{JSON.stringify(r.details, null, 2)}</div> })()}
          </>
        )}</Loading>
      </Card>
    </div>
  )
}

/* ================================================================== Labs, seats, equipment, slots */
function SeatEditor({ lab }) {
  const act = useAction()
  const [g, setG] = useState({ rows: 4, cols: 6, aisle_after: '3', gpu_cols: '' })
  const seats = useData(() => api(`/admin/labs/${lab.id}/seats`), [lab.id])
  const nums = (s) => s.split(',').map((x) => +x.trim()).filter(Boolean)
  return (
    <Card title={`Seat layout · ${lab.name}`}>
      <div className="form-grid">
        <Field label="Rows"><Input type="number" aria-label="grid rows" value={g.rows} onChange={(e) => setG({ ...g, rows: +e.target.value })} /></Field>
        <Field label="Seats per row"><Input type="number" aria-label="grid cols" value={g.cols} onChange={(e) => setG({ ...g, cols: +e.target.value })} /></Field>
        <Field label="Aisle after seat #" hint="e.g. 3 or 2,4"><Input aria-label="aisle after" value={g.aisle_after} onChange={(e) => setG({ ...g, aisle_after: e.target.value })} /></Field>
        <Field label="GPU seat columns" hint="e.g. 1,6"><Input aria-label="gpu columns" value={g.gpu_cols} onChange={(e) => setG({ ...g, gpu_cols: e.target.value })} /></Field>
      </div>
      <Btn className="mt-3" onClick={() => (!seats.data || !seats.data.length || window.confirm('Replace the current layout?')) && act(() => api(`/admin/labs/${lab.id}/seats/grid`, 'POST', { rows: g.rows, cols: g.cols, aisle_after: nums(g.aisle_after), gpu_cols: nums(g.gpu_cols) }), (r) => `${r.created} seats created`)}>Generate layout</Btn>
      <div className="mt-4">
        <Loading state={seats}>{(ss) => <>
          <SeatMap adminMode seats={ss.map((s) => ({ ...s, state: s.status === 'active' ? 'free' : 'disabled' }))} rows={Math.max(0, ...ss.map((s) => s.row)) + 1} cols={Math.max(0, ...ss.map((s) => s.col)) + 1}
            onToggle={(s) => act(() => api(`/admin/seats/${s.id}`, 'PATCH', { status: s.state === 'free' ? 'disabled' : 'active' }), `Seat ${s.label} ${s.state === 'free' ? 'disabled' : 'enabled'}`)} />
          {ss.length > 0 && <p className="small muted mt-2">Click a seat to disable/enable it (broken PC, reserved…). Seats with upcoming bookings cannot be disabled.</p>}
        </>}</Loading>
      </div>
    </Card>
  )
}

function EquipmentEditor({ lab }) {
  const act = useAction()
  const [f, setF] = useState({ name: '', quantity: 1 })
  const eq = useData(() => api(`/admin/labs/${lab.id}/equipment`), [lab.id])
  return (
    <Card title={`Equipment · ${lab.name}`}>
      <Row><Input placeholder="e.g. gpu, oscilloscope" aria-label="equipment name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        <Input type="number" className="w-20" aria-label="equipment quantity" value={f.quantity} onChange={(e) => setF({ ...f, quantity: +e.target.value })} />
        <Btn disabled={!f.name} onClick={() => act(async () => { await api(`/admin/labs/${lab.id}/equipment`, 'POST', f); setF({ name: '', quantity: 1 }) }, 'Equipment saved')}>Add</Btn></Row>
      <Loading state={eq}>{(rows) => (
        <Table head={['Item', 'Qty', 'Status', '']} rows={rows.map((e) => (
          <tr key={e.id}><Td>{e.name}</Td><Td mono>{e.quantity}</Td><Td><Status s={e.status} /></Td>
            <Td><Row className="!my-0"><Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/equipment/${e.id}`, 'PUT', { name: e.name, quantity: e.quantity, status: e.status === 'available' ? 'maintenance' : 'available' }), 'Status changed')}>{e.status === 'available' ? 'Maintenance' : 'Available'}</Btn>
              <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/equipment/${e.id}`, 'DELETE'), 'Removed')}>Remove</Btn></Row></Td></tr>
        ))} empty="No equipment recorded. Requests needing equipment are matched against available items." />
      )}</Loading>
    </Card>
  )
}

export function LabsPage() {
  const act = useAction()
  const [lab, setLab] = useState({ name: '', location: '', equipment: '' })
  const [sel, setSel] = useState(null)
  const [slotTab, setSlotTab] = useState('bulk')
  const [slot, setSlot] = useState({ lab_id: '', start: '', end: '', capacity: 2 })
  const tomorrow = new Date(Date.now() + 864e5).toISOString().slice(0, 10)
  const [bulk, setBulk] = useState({ date_from: tomorrow, date_to: tomorrow, day_start: '09:00', day_end: '17:00', duration_minutes: 60, capacity: '', weekdays: [0, 1, 2, 3, 4] })
  const st = useData(async () => ({ labs: await api('/labs'), slots: await api('/admin/slots') }))
  return (
    <Loading state={st}>{({ labs, slots }) => {
      const cur = labs.find((l) => l.id === sel) || labs[0]
      return (
        <div className="stack">
          <div className="grid-2">
            <Card title="Laboratories">
              <Row>
                <Input placeholder="lab name" aria-label="lab name" value={lab.name} onChange={(e) => setLab({ ...lab, name: e.target.value })} />
                <Input placeholder="location" aria-label="lab location" value={lab.location} onChange={(e) => setLab({ ...lab, location: e.target.value })} />
                <Input placeholder="equipment csv" value={lab.equipment} onChange={(e) => setLab({ ...lab, equipment: e.target.value })} />
                <Btn disabled={!lab.name} onClick={() => act(async () => { await api('/admin/labs', 'POST', lab); setLab({ name: '', location: '', equipment: '' }) }, 'Lab added')}>Add lab</Btn>
              </Row>
              <Table head={['ID', 'Lab', 'Seats', 'Equipment', 'Status', '']} rows={labs.map((l) => (
                <tr key={l.id} className={cur && cur.id === l.id ? 'bg-acc/10' : ''}><Td mono>{l.id}</Td><Td><button className="underline" onClick={() => setSel(l.id)}>{l.name}</button></Td><Td mono>{l.seat_count}</Td><Td className="small">{l.equipment}</Td>
                  <Td><Status s={l.active === false ? 'disabled' : 'active'} /></Td>
                  <Td><Row className="!my-0"><Btn alt className="btn-sm" onClick={() => setSel(l.id)}>Manage</Btn>
                    <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/labs/${l.id}`, 'PATCH', { active: l.active === false }), l.active === false ? 'Lab activated' : 'Lab deactivated')}>{l.active === false ? 'Activate' : 'Deactivate'}</Btn></Row></Td></tr>
              ))} />
            </Card>
            <Card title="Create time slots">
              <Tabs value={slotTab} onChange={setSlotTab} tabs={[['bulk', 'Generate many'], ['single', 'Single slot']]} />
              {slotTab === 'single' ? (
                <div className="form-grid">
                  <Field label="Lab"><select className="field" aria-label="slot lab" value={slot.lab_id} onChange={(e) => setSlot({ ...slot, lab_id: e.target.value })}>
                    <option value="">lab…</option>{labs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select></Field>
                  <Field label="Start (local)"><Input type="datetime-local" aria-label="slot start" value={slot.start} onChange={(e) => setSlot({ ...slot, start: e.target.value })} /></Field>
                  <Field label="End (local)"><Input type="datetime-local" aria-label="slot end" value={slot.end} onChange={(e) => setSlot({ ...slot, end: e.target.value })} /></Field>
                  <Field label="Capacity"><Input type="number" aria-label="capacity" value={slot.capacity} onChange={(e) => setSlot({ ...slot, capacity: +e.target.value })} /></Field>
                  <Btn onClick={() => act(() => api('/admin/slots', 'POST', { lab_id: +slot.lab_id, start: toUtcIso(slot.start), end: toUtcIso(slot.end), capacity: slot.capacity }), 'Slot added')}>Add slot</Btn>
                </div>
              ) : (
                <>
                  <div className="form-grid">
                    <Field label="Lab"><select className="field" aria-label="bulk lab" value={bulk.lab_id || (cur && cur.id) || ''} onChange={(e) => setBulk({ ...bulk, lab_id: +e.target.value })}>
                      {labs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select></Field>
                    <Field label="From"><Input type="date" aria-label="bulk from" value={bulk.date_from} onChange={(e) => setBulk({ ...bulk, date_from: e.target.value })} /></Field>
                    <Field label="To"><Input type="date" aria-label="bulk to" value={bulk.date_to} onChange={(e) => setBulk({ ...bulk, date_to: e.target.value })} /></Field>
                    <Field label="Day start (UTC)"><Input type="time" aria-label="bulk day start" value={bulk.day_start} onChange={(e) => setBulk({ ...bulk, day_start: e.target.value })} /></Field>
                    <Field label="Day end (UTC)"><Input type="time" aria-label="bulk day end" value={bulk.day_end} onChange={(e) => setBulk({ ...bulk, day_end: e.target.value })} /></Field>
                    <Field label="Slot minutes"><Input type="number" aria-label="bulk minutes" value={bulk.duration_minutes} onChange={(e) => setBulk({ ...bulk, duration_minutes: +e.target.value })} /></Field>
                    <Field label="Capacity" hint="blank = number of seats"><Input type="number" aria-label="bulk capacity" value={bulk.capacity} onChange={(e) => setBulk({ ...bulk, capacity: e.target.value })} /></Field>
                  </div>
                  <Row className="mt-2">{['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((d, i) => (
                    <label key={d} className="small"><input type="checkbox" checked={bulk.weekdays.includes(i)} onChange={() => setBulk({ ...bulk, weekdays: bulk.weekdays.includes(i) ? bulk.weekdays.filter((x) => x !== i) : [...bulk.weekdays, i] })} /> {d}</label>))}</Row>
                  <Btn className="mt-2" onClick={() => act(() => api('/admin/slots/bulk', 'POST', { ...bulk, lab_id: bulk.lab_id || (cur && cur.id), capacity: bulk.capacity ? +bulk.capacity : null }), (r) => `${r.created} slots created`)}>Generate slots</Btn>
                </>
              )}
            </Card>
          </div>
          {cur && <div className="grid-2"><SeatEditor lab={cur} /><EquipmentEditor lab={cur} /></div>}
          <Card title="Slots & resource capacity">
            <Table head={['#', 'Lab', 'Start', 'Free', 'Status', '']} rows={slots.map((s) => (
              <tr key={s.id}><Td mono>{s.id}</Td><Td>{s.lab}</Td><Td>{fmt(s.start)}</Td><Td mono>{s.remaining}/{s.capacity}</Td><Td><Status s={s.status} /></Td>
                <Td><Row className="!my-0">
                  <Btn alt className="btn-sm" onClick={() => { const c = window.prompt('New capacity', s.capacity); c && act(() => api(`/admin/slots/${s.id}`, 'PATCH', { capacity: +c }), 'Capacity updated') }}>Capacity</Btn>
                  {s.status === 'open' ? <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/slots/${s.id}/close`, 'POST'), 'Slot closed')}>Close</Btn>
                    : <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/slots/${s.id}`, 'PATCH', { status: 'open' }), 'Slot reopened')}>Reopen</Btn>}
                </Row></Td></tr>
            ))} />
          </Card>
        </div>
      )
    }}</Loading>
  )
}

/* ================================================================== Rounds */
export function RoundsPage() {
  const act = useAction()
  const [deadline, setDeadline] = useState('')
  const st = useData(() => api('/admin/rounds'))
  return (
    <Loading state={st}>{(rounds) => (
      <Card title="Allocation rounds">
        <Row>
          <Input type="datetime-local" aria-label="deadline" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
          <Btn disabled={!deadline} onClick={() => act(() => api('/admin/rounds', 'POST', { deadline: toUtcIso(deadline) }), 'Round created')}>Create round</Btn>
        </Row>
        <Mute className="block text-sm">With automatic allocation ON the open round is allocated every interval; "Run now" triggers it immediately through the same locked path (a round runs once).</Mute>
        <Table head={['ID', 'Round', 'Status', 'Deadline', 'Policy', 'Quota', 'Completed', '']} rows={rounds.map((r) => (
          <tr key={r.id}><Td mono>{r.id}</Td><Td>#{r.number}</Td><Td><Status s={r.status} /></Td><Td>{fmt(r.deadline)}</Td><Td>{r.policy}</Td><Td mono>{r.first_time_quota}</Td><Td className="small">{fmt(r.completed_at)}</Td>
            <Td>{r.status === 'open' && <Btn className="btn-sm" onClick={() => act(() => api(`/admin/rounds/${r.id}/run`, 'POST'), (x) => `Allocated ${x.allocated} · unsuccessful ${x.unsuccessful} · team allocated ${x.team_allocated}`)}>Run now</Btn>}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ================================================================== Operations: queues, bookings, exceptions, attendance */
export function MonitorPage() {
  const act = useAction()
  const [which, setWhich] = useState('waitlist')
  const [day, setDay] = useState(new Date().toISOString().slice(0, 10))
  const [note, setNote] = useState({})
  const src = { waitlist: '/admin/waitlist', requests: '/admin/requests', bookings: '/admin/bookings', teams: '/admin/team-requests', teambookings: '/admin/team-bookings',
    exchanges: '/admin/exchanges', exceptions: '/admin/exceptions', attendance: `/admin/attendance?day=${day}` }[which]
  const st = useData(() => api(src), [which, day])
  const tabs = [['waitlist', 'Fairness queue'], ['requests', 'Request queue'], ['bookings', 'Bookings'], ['teams', 'Team requests'], ['teambookings', 'Team bookings'],
    ['exchanges', 'Exchanges'], ['exceptions', 'Exceptions'], ['attendance', 'Attendance']]
  return (
    <Card title="Queues, bookings, team requests & exchanges">
      <Tabs value={which} onChange={setWhich} tabs={tabs} />
      {which === 'attendance' && <Row><Field label="Day"><Input type="date" aria-label="attendance day" value={day} onChange={(e) => setDay(e.target.value)} /></Field></Row>}
      <Loading state={st}>{(d) => {
        if (which === 'waitlist') return (
          <>
            <p className="small muted">{d.round ? `Round #${d.round.number} · ${d.round.policy} · next allocation ${fmt(d.round.deadline)} — exact order the allocator will use` : 'No open round.'}</p>
            <Table head={['Pos.', 'Student', 'Request', 'Missed prev.', 'Consec. failures', 'Carried', 'Preferences']} rows={d.queue.map((q) => (
              <tr key={q.request_id}><Td mono>{q.position}</Td><Td>{q.student}</Td><Td mono>{q.request_id}</Td><Td>{q.missed_previous ? 'yes' : 'no'}</Td><Td mono>{q.consecutive_failures}</Td><Td>{q.carried ? 'yes' : ''}</Td><Td mono>{q.preferences.join(', ')}</Td></tr>
            ))} empty="Nobody is waiting." />
            <h3 className="font-bold text-sm mt-4 mb-1">Waitlist offers</h3>
            <Table head={['#', 'Student', 'Slot', 'Status', 'Expires']} rows={d.offers.map((o) => <tr key={o.id}><Td mono>{o.id}</Td><Td mono>{o.student_id}</Td><Td mono>{o.slot_id}</Td><Td><Status s={o.status} /></Td><Td>{fmt(o.expires_at)}</Td></tr>)} />
          </>)
        if (which === 'requests') return <Table head={['#', 'Student', 'Round', 'Status', 'Preferences', 'Submitted']} rows={d.map((r) => (
          <tr key={r.id}><Td mono>{r.id}</Td><Td>{r.student || r.student_id}</Td><Td mono>{r.round_id}</Td><Td><Status s={r.status} /></Td><Td mono>{(r.preferences || []).join(', ')}</Td><Td className="small">{fmt(r.submitted_at)}</Td></tr>))} />
        if (which === 'bookings') return <Table head={['#', 'Student', 'Lab', 'Start', 'Seat', 'Status', 'Source', '']} rows={d.map((b) => (
          <tr key={b.id}><Td mono>{b.id}</Td><Td>{b.student || b.student_id}</Td><Td>{b.lab}</Td><Td>{fmt(b.start)}</Td><Td mono>{b.seat || '—'}</Td><Td><Status s={b.status} /></Td><Td className="small">{b.source}</Td>
            <Td>{b.status === 'confirmed' && (b.team_booking_id
              ? <Btn alt className="btn-sm" onClick={() => window.confirm('Cancel the whole team booking?') && act(() => api(`/admin/team-bookings/${b.team_booking_id}/cancel`, 'POST'), 'Team booking cancelled')}>Cancel team</Btn>
              : <Btn alt className="btn-sm" onClick={() => window.confirm('Cancel this booking? The seat is reallocated fairly.') && act(() => api(`/admin/bookings/${b.id}/cancel`, 'POST'), 'Booking cancelled')}>Cancel</Btn>)}</Td></tr>))} />
        if (which === 'teams') return <Table head={['#', 'Team', 'Round', 'Status', 'Block', 'Members']} rows={d.map((t) => (
          <tr key={t.id}><Td mono>{t.id}</Td><Td mono>{t.team_id}</Td><Td mono>{t.round_id}</Td><Td><Status s={t.status} /></Td><Td mono>{t.start_slot_ids.join(',')}×{t.consecutive_slots}</Td><Td mono>{t.members.join(',')}</Td></tr>))} />
        if (which === 'teambookings') return <Table head={['#', 'Team', 'Kind', 'Slots', 'Members / seats', 'Status']} rows={d.map((t) => (
          <tr key={t.id}><Td mono>{t.id}</Td><Td>{t.team}</Td><Td><Badge tone="info">{t.kind}</Badge></Td><Td className="small">{t.slots.map((s) => fmt(s.start)).join(' → ')}</Td>
            <Td className="small">{t.members.map((m) => `${m.name}:${m.seat || '—'}`).join(', ')}</Td><Td><Status s={t.status} /></Td></tr>))} />
        if (which === 'exchanges') return <Table head={['#', 'Kind', 'Bookings', 'Consents', 'Status', 'Reason']} rows={d.map((e) => (
          <tr key={e.id}><Td mono>{e.id}</Td><Td>{e.kind}</Td><Td mono>{e.booking_ids.join('→')}</Td><Td mono>{e.consents.join(',')}</Td><Td><Status s={e.status} /></Td><Td className="small">{e.failure_reason || ''}</Td></tr>))} />
        if (which === 'exceptions') return <Table head={['#', 'Student', 'Slot', 'Reason', 'Status', '']} rows={d.map((x) => (
          <tr key={x.id}><Td mono>{x.id}</Td><Td>{x.student}</Td><Td>{x.slot.lab} · {fmt(x.slot.start)}</Td><Td className="small">{x.reason}</Td><Td><Status s={x.status} /></Td>
            <Td>{x.status === 'pending' && <Row className="!my-0">
              <Input className="w-32" placeholder="note" aria-label={`note ${x.id}`} value={note[x.id] || ''} onChange={(e) => setNote({ ...note, [x.id]: e.target.value })} />
              <Btn className="btn-sm" onClick={() => act(() => api(`/admin/exceptions/${x.id}/decide`, 'POST', { approve: true, note: note[x.id] || '' }), 'Approved: booking created')}>Approve</Btn>
              <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/exceptions/${x.id}/decide`, 'POST', { approve: false, note: note[x.id] || '' }), 'Rejected')}>Reject</Btn></Row>}</Td></tr>))} empty="No exceptional requests." />
        return <Table head={['Booking', 'Student', 'Slot', 'Seat', 'Checked in', 'Presence', '']} rows={d.map((a) => (
          <tr key={a.booking_id}><Td mono>{a.booking_id}</Td><Td>{a.student}</Td><Td>{a.slot.lab} · {fmt(a.slot.start)}</Td><Td mono>{a.seat || '—'}</Td><Td className="small">{fmt(a.checked_in_at) || '—'}</Td><Td>{a.presence ? <Status s={a.presence} /> : '—'}</Td>
            <Td><Row className="!my-0"><Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/bookings/${a.booking_id}/presence`, 'POST', { presence: 'present' }), 'Marked present')}>Present</Btn>
              <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/bookings/${a.booking_id}/presence`, 'POST', { presence: 'no_show' }), 'Marked no-show')}>No-show</Btn></Row></Td></tr>))} empty="No bookings on this day." />
      }}</Loading>
    </Card>
  )
}

/* ================================================================== Students & teams */
export function StudentsPage() {
  const act = useAction()
  const [tab, setTab] = useState('students')
  const [open, setOpen] = useState(null)
  const [q, setQ] = useState('')
  const st = useData(() => api(tab === 'students' ? '/admin/students' : '/admin/teams'), [tab])
  const bk = useData(() => (open ? api(`/admin/students/${open}/bookings`) : Promise.resolve([])), [open])
  return (
    <div className="stack">
      <Tabs value={tab} onChange={setTab} tabs={[['students', 'Students'], ['teams', 'Teams']]} />
      <Card title={tab === 'students' ? 'Students' : 'Teams'}>
        {tab === 'students' && <Row><Input placeholder="search name or email" aria-label="search students" value={q} onChange={(e) => setQ(e.target.value)} /></Row>}
        <Loading state={st}>{(rows) => tab === 'students' ? (
          <Table head={['#', 'Name', 'Email', 'Role', 'Bookings', 'Cancels', 'Waiting', 'Fairness', 'Status', '']} rows={rows.filter((s) => !q || (s.name + s.email).toLowerCase().includes(q.toLowerCase())).map((s) => (
            <tr key={s.id}><Td mono>{s.id}</Td><Td>{s.name}</Td><Td className="small">{s.email}</Td><Td><Badge tone={s.role === 'admin' ? 'info' : 'mute'}>{s.role}</Badge></Td>
              <Td mono>{s.bookings}</Td><Td mono>{s.cancellations}</Td><Td mono>{s.waiting_requests}</Td>
              <Td className="small mono">{s.fairness ? `miss:${s.fairness.missed_previous ? 'y' : 'n'} streak:${s.fairness.consecutive_failures} got:${s.fairness.total_allocations}` : '—'}</Td>
              <Td><Status s={s.active ? 'active' : 'disabled'} /></Td>
              <Td><Row className="!my-0"><Btn alt className="btn-sm" onClick={() => setOpen(open === s.id ? null : s.id)}>Bookings</Btn>
                {s.role !== 'admin' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/students/${s.id}`, 'PATCH', { active: !s.active }), s.active ? 'Account deactivated' : 'Account activated')}>{s.active ? 'Deactivate' : 'Activate'}</Btn>}</Row></Td></tr>
          ))} />
        ) : (
          <Table head={['#', 'Team', 'Leader', 'Members']} rows={rows.map((t) => (
            <tr key={t.id}><Td mono>{t.id}</Td><Td>{t.name}</Td><Td>{t.leader}</Td><Td className="small">{t.members.map((m) => `${m.name}${m.status === 'invited' ? ' (invited)' : ''}`).join(', ')}</Td></tr>
          ))} />
        )}</Loading>
      </Card>
      {open && tab === 'students' && (
        <Card title={`Bookings of student #${open}`}>
          <Loading state={bk}>{(rows) => <Table head={['#', 'Lab', 'Start', 'Seat', 'Status', 'Source', '']} rows={rows.map((b) => (
            <tr key={b.id}><Td mono>{b.id}</Td><Td>{b.slot.lab}</Td><Td>{fmt(b.slot.start)}</Td><Td mono>{b.seat || '—'}</Td><Td><Status s={b.status} /></Td><Td className="small">{b.source}</Td>
              <Td>{b.status === 'confirmed' && <Btn alt className="btn-sm" onClick={() => window.confirm('Cancel this booking?') && act(() => api(`/admin/bookings/${b.id}/cancel`, 'POST'), 'Booking cancelled')}>Cancel</Btn>}</Td></tr>))} />}</Loading>
        </Card>
      )}
    </div>
  )
}

/* ================================================================== GPU cluster */
export function GpuAdminPage() {
  const act = useAction()
  usePoll(4000)
  const devs = useData(() => api('/admin/gpu/devices'))
  const jobs = useData(() => api('/admin/gpu/jobs'))
  const labs = useData(() => api('/labs'))
  return (
    <div className="stack">
      <Card title="Devices">
        <Note>Devices are registered by GPU runners from real hardware (nvidia-smi). Nodes without a GPU may expose labelled CPU execution slots (kind “cpu”). Set a device to maintenance to stop new jobs, or to the interactive pool to keep it for in-lab use.</Note>
        <Loading state={devs}>{(rows) => (
          <Table head={['#', 'Device', 'Node', 'Kind', 'Memory', 'Utilisation', 'Pool', 'Lab', 'Status', 'Running job', 'Last seen', '']} rows={rows.map((d) => (
            <tr key={d.id}><Td mono>{d.id}</Td><Td>{d.name}</Td><Td mono className="small">{d.node}</Td><Td><Badge tone={d.kind === 'cuda' ? 'ok' : 'mute'}>{d.kind}</Badge></Td>
              <Td mono className="small">{d.kind === 'cuda' ? `${d.memory_used_mb}/${d.memory_mb} MB` : '—'}</Td><Td><Progress value={(d.utilization || 0) / 100} label={`device ${d.id} utilisation`} /></Td>
              <Td><Select aria-label={`pool ${d.id}`} value={d.pool} onChange={(e) => act(() => api(`/admin/gpu/devices/${d.id}`, 'PATCH', { pool: e.target.value }), 'Pool updated')}><option>batch</option><option>interactive</option></Select></Td>
              <Td><Select aria-label={`lab ${d.id}`} value={d.lab_id || ''} onChange={(e) => act(() => api(`/admin/gpu/devices/${d.id}`, 'PATCH', { lab_id: +e.target.value || 0 }), 'Lab updated')}><option value="">—</option>{(labs.data || []).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Td>
              <Td><Status s={d.status} /></Td><Td mono>{d.job_id || ''}</Td><Td className="small">{fmt(d.last_seen_at)}</Td>
              <Td>{d.status !== 'offline' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/gpu/devices/${d.id}`, 'PATCH', { status: d.status === 'maintenance' ? 'online' : 'maintenance' }), 'Status updated')}>{d.status === 'maintenance' ? 'Bring online' : 'Maintenance'}</Btn>}</Td></tr>
          ))} empty="No runner has registered devices. Start `python -m app.gpu_runner` on a GPU machine." />
        )}</Loading>
      </Card>
      <Card title="Training jobs">
        <Loading state={jobs}>{(rows) => (
          <Table head={['#', 'Student', 'Name', 'Template', 'Devices', 'Status', 'Progress', 'Node', 'Submitted', '']} rows={rows.map((j) => (
            <tr key={j.id}><Td mono>{j.id}</Td><Td>{j.student}</Td><Td>{j.name}</Td><Td className="small">{j.template}</Td><Td mono>{j.gpus_requested}</Td><Td><Status s={j.status} /></Td>
              <Td><Progress value={j.progress} /></Td><Td mono className="small">{j.node || ''}</Td><Td className="small">{fmt(j.submitted_at)}</Td>
              <Td>{['queued', 'running'].includes(j.status) && <Btn alt className="btn-sm" onClick={() => act(() => api(`/gpu/jobs/${j.id}/cancel`, 'POST'), 'Cancellation requested')}>Cancel</Btn>}</Td></tr>
          ))} empty="No jobs." />
        )}</Loading>
      </Card>
    </div>
  )
}

/* ================================================================== Policy */
const POLICY_GROUPS = [
  ['Fairness & allocation', ['ranking_policy', 'first_time_quota', 'fairness_window_rounds', 'aging_threshold_rounds', 'lottery_seed', 'round_interval_minutes',
    'weight_missed_previous', 'weight_consecutive_failures', 'weight_total_failures', 'weight_aging']],
  ['Booking rules', ['direct_booking_enabled', 'direct_booking_respect_queue', 'max_active_bookings_per_student', 'max_booking_hours_per_week', 'booking_horizon_days',
    'cancellation_deadline_hours', 'default_slot_minutes', 'checkin_window_minutes']],
  ['TeamSync', ['team_max_size', 'allow_partial_team_allocation', 'team_seat_adjacency', 'team_nearby_max_distance']],
  ['FlexiSlot', ['exchange_deadline_hours', 'exchange_max_per_student', 'exchange_window_days', 'exchange_max_cycle_len', 'exchange_proposal_ttl_hours']],
  ['Waitlist & attendance', ['offer_window_minutes', 'confirmation_enabled', 'confirmation_lead_hours', 'confirmation_window_hours', 'grace_minutes', 'release_unconfirmed']],
  ['GPU training', ['gpu_max_running_per_student', 'gpu_max_queued_per_student', 'gpu_max_gpus_per_job', 'gpu_max_runtime_minutes', 'gpu_max_memory_mb', 'gpu_allow_custom_commands']],
]

export function PolicyPage() {
  const act = useAction()
  const st = useData(() => api('/admin/policy'))
  const [edit, setEdit] = useState({})
  return (
    <Loading state={st}>{(p) => {
      const known = new Set(POLICY_GROUPS.flatMap((g) => g[1]))
      const groups = [...POLICY_GROUPS, ['Other', Object.keys(p).filter((k) => !known.has(k))]].filter((g) => g[1].length)
      const field = (k) => {
        const v = p[k]; const cur = k in edit ? edit[k] : v
        return (
          <Row key={k}>
            <label className="font-mono text-sm w-72" htmlFor={`p-${k}`}>{k}</label>
            {k === 'ranking_policy' ? (
              <select id={`p-${k}`} className="field" value={cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })}><option>lexicographic</option><option>numeric</option></select>
            ) : typeof v === 'boolean' ? (
              <input id={`p-${k}`} type="checkbox" checked={!!cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.checked })} />
            ) : (
              <Input id={`p-${k}`} value={cur} onChange={(e) => setEdit({ ...edit, [k]: e.target.value === '' || isNaN(+e.target.value) ? e.target.value : +e.target.value })} />
            )}
          </Row>
        )
      }
      return (
        <div className="stack">
          <div className="grid-2">{groups.map(([title, keys]) => <Card key={title} title={title}>{keys.filter((k) => k in p).map(field)}</Card>)}</div>
          <Card>
            <Row><Btn disabled={!Object.keys(edit).length} onClick={() => act(async () => { await api('/admin/policy', 'PUT', edit); setEdit({}) }, 'Policy saved')}>Save</Btn>
              {Object.keys(edit).length > 0 && <><Badge tone="warn">{Object.keys(edit).length} unsaved change(s)</Badge><Btn alt onClick={() => setEdit({})}>Discard</Btn></>}</Row>
            <Mute className="block text-xs mt-2">first_time_quota is a fraction (0–1) of free capacity. Weights only apply to the numeric policy. team_seat_adjacency: 8 (diagonals count) or 4. offer_window_minutes: 0 allocates released seats immediately.</Mute>
          </Card>
        </div>
      )
    }}</Loading>
  )
}

/* ================================================================== Analytics (live data) */
function HBars({ rows, valueKey, labelKey, fmtV = pct, max = 1 }) {
  return (
    <div className="grid gap-2">{rows.map((r) => (
      <div key={r[labelKey]} className="grid items-center gap-2" style={{ gridTemplateColumns: '140px 1fr 70px' }}>
        <span className="small truncate">{r[labelKey]}</span>
        <div className="progress" style={{ height: 12 }}><div className="progress-bar" style={{ width: `${Math.min(100, (r[valueKey] / (max || 1)) * 100)}%` }} /></div>
        <span className="small mono">{fmtV(r[valueKey])}</span>
      </div>))}</div>
  )
}

export function AnalyticsPage() {
  const [days, setDays] = useState(14)
  const st = useData(() => api(`/admin/analytics?days=${days}`), [days])
  return (
    <Loading state={st}>{(a) => (
      <div className="stack">
        <Row><Field label="Window"><Select aria-label="analytics window" value={days} onChange={(e) => setDays(+e.target.value)}>{[1, 7, 14, 30, 90].map((d) => <option key={d} value={d}>last {d} day(s)</option>)}</Select></Field></Row>
        <div className="stat-grid">
          <Stat label="Lab utilisation" value={pct(a.utilization.overall)} hint="booked ÷ offered seat-hours" testid="an-util" />
          <Stat label="Allocation success" value={pct(a.allocation.success_rate)} hint={`${a.allocation.allocated}/${a.allocation.decisions} decisions`} testid="an-success" />
          <Stat label="Jain's fairness index" value={a.fairness.jain_index.toFixed(3)} hint={`${a.fairness.students} participating students`} testid="an-jain" />
          <Stat label="Avg waiting" value={`${a.waiting.avg_rounds} rounds`} hint={`${a.waiting.avg_minutes} min to allocation`} />
          <Stat label="Cancellations" value={a.cancellations.count} hint={`${pct(a.cancellations.rate)} of bookings`} />
          <Stat label="Allocation runs" value={a.runs.total} hint={`avg ${a.runs.avg_duration_ms} ms · ${a.runs.by_status.failed || 0} failed`} tone={a.runs.by_status.failed ? 'warn' : undefined} />
          <Stat label="GPU devices online" value={`${a.gpu.devices_online}/${a.gpu.devices}`} hint={`avg utilisation ${a.gpu.avg_utilization}%`} />
        </div>
        <div className="grid-2">
          <Card title="Utilisation per lab">{a.utilization.per_lab.length ? <HBars rows={a.utilization.per_lab} labelKey="lab" valueKey="utilization" /> : <Empty>No slots in this window.</Empty>}</Card>
          <Card title="Allocation success per round">{a.allocation.per_round.length ? <HBars rows={a.allocation.per_round.map((r) => ({ ...r, label: `round #${r.number}` }))} labelKey="label" valueKey="success_rate" /> : <Empty>No allocation decisions yet.</Empty>}</Card>
          <Card title="Allocations per student (distribution)">
            {Object.keys(a.fairness.allocation_distribution).length ? <HBars rows={Object.entries(a.fairness.allocation_distribution).map(([k, v]) => ({ k: `${k} allocation(s)`, v }))} labelKey="k" valueKey="v" fmtV={(v) => `${v} stud.`} max={Math.max(...Object.values(a.fairness.allocation_distribution))} /> : <Empty>No data.</Empty>}
          </Card>
          <Card title="Cancellations & GPU jobs">
            {Object.keys(a.cancellations.by_day).length ? <dl className="kv">{Object.entries(a.cancellations.by_day).map(([d, n]) => <Fragment key={d}><dt>{d}</dt><dd>{n} cancelled</dd></Fragment>)}</dl> : <p className="small muted">No cancellations in this window.</p>}
            <div className="chip-row mt-3">{Object.entries(a.gpu.jobs_by_status).map(([k, v]) => <Badge key={k} tone="info">{k}: {v}</Badge>)}</div>
          </Card>
        </div>
      </div>
    )}</Loading>
  )
}

/* ================================================================== Alerts */
export function AlertsPage() {
  const act = useAction()
  const [all, setAll] = useState(false)
  const st = useData(() => api(`/admin/alerts?include_acknowledged=${all}`), [all])
  return (
    <Card title="Alerts">
      <Row><label className="toggle"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> include acknowledged</label>
        <Btn alt className="btn-sm" onClick={() => act(() => api('/admin/alerts/ack-all', 'POST'), (r) => `${r.acknowledged} acknowledged`)}>Acknowledge all</Btn></Row>
      <Loading state={st}>{(rows) => <Table head={['#', 'When', 'Severity', 'Kind', 'Message', '']} rows={rows.map((a) => (
        <tr key={a.id}><Td mono>{a.id}</Td><Td className="small">{fmt(a.created_at)}</Td><Td><Status s={a.severity} /></Td><Td>{a.kind}</Td><Td className="small">{a.message}</Td>
          <Td>{!a.acknowledged_at ? <Btn alt className="btn-sm" onClick={() => act(() => api(`/admin/alerts/${a.id}/ack`, 'POST'), 'Acknowledged')}>Acknowledge</Btn> : <Badge tone="mute">acknowledged</Badge>}</Td></tr>
      ))} empty="No alerts — failed allocation runs, resource conflicts and system errors appear here." />}</Loading>
    </Card>
  )
}

/* ================================================================== Simulator + audit (unchanged behaviour) */
const METRICS = [['allocation_success_rate', 'Allocation success rate'], ['first_time_success_rate', 'First-time success rate'],
  ['preference_satisfaction', 'Preference satisfaction'], ['lab_utilization', 'Lab utilization'], ['jain_index', "Jain's fairness index"]]

export function SimulatorPage() {
  const act = useAction()
  const [p, setP] = useState({ n_students: 80, n_rounds: 10, slots_per_round: 10, cap_per_slot: 2, participation: 0.6, prefs_k: 3, quota: 0.2, seed: 1, aging: 0, ranking: 'lexicographic' })
  const [res, setRes] = useState(null)
  return (
    <div className="grid gap-4">
      <Card title="Fairness simulator">
        <div className="form-grid">
          {Object.keys(p).filter((k) => k !== 'ranking').map((k) => (
            <Field key={k} label={k}><Input aria-label={k} value={p[k]} onChange={(e) => setP({ ...p, [k]: +e.target.value })} /></Field>
          ))}
          <Field label="ranking"><select className="field" aria-label="ranking" value={p.ranking} onChange={(e) => setP({ ...p, ranking: e.target.value })}><option>lexicographic</option><option>numeric</option></select></Field>
        </div>
        <Btn className="mt-3" onClick={() => act(async () => setRes(await api('/admin/simulations', 'POST', p)), 'Simulation complete')}>Run all policies</Btn>
        <Mute className="block text-sm mt-2">Every policy sees the identical generated dataset; the same seed always reproduces the same result. (Simulated workload — see Analytics for live data.)</Mute>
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
  const st = useData(() => api('/admin/audit?limit=200'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Audit log">
        <Table head={['When', 'Actor', 'Action', 'Entity', 'Detail']} rows={rows.map((a) => (
          <tr key={a.id}><Td mono className="small">{fmt(a.created_at)}</Td><Td>{a.actor_id ?? 'system'}</Td><Td>{a.action}</Td><Td>{a.entity} {a.entity_id ?? ''}</Td><Td mono className="text-mute small">{JSON.stringify(a.detail)}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}
