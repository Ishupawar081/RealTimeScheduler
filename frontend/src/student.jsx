import { useEffect, useMemo, useState } from 'react'
import { api, fmt, toUtcIso, uuid } from './api'
import {
  Badge, Btn, Card, Empty, Field, Input, Loading, Mute, Note, Progress, Row, SeatMap, Select, Status, Table, Tabs, Tag, Td,
  useAction, useApp, useData, usePoll,
} from './ui'

const hm = (d) => fmt(d)
const shortTime = (d) => { if (!d) return ''; const s = /Z|[+-]\d\d:?\d\d$/.test(d) ? d : d + 'Z'; return new Date(s).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) }
const dayOf = (d) => { const s = /Z|[+-]\d\d:?\d\d$/.test(d) ? d : d + 'Z'; return new Date(s).toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' }) }
const groupByDay = (slots) => slots.reduce((acc, s) => { (acc[dayOf(s.start)] ||= []).push(s); return acc }, {})

/* ================================================================== Book a seat (direct) */
export function BookSeatPage() {
  const act = useAction()
  const { toast } = useApp()
  const [labId, setLabId] = useState('')
  const [slotId, setSlotId] = useState(null)
  const [seat, setSeat] = useState(null)
  const [why, setWhy] = useState('')
  const labs = useData(() => api('/labs'))
  const slots = useData(() => (labId ? api(`/slots?lab_id=${labId}`) : Promise.resolve([])), [labId])
  const map = useData(() => (slotId ? api(`/slots/${slotId}/seats`) : Promise.resolve(null)), [slotId])
  useEffect(() => { setSeat(null) }, [slotId])
  useEffect(() => { if (!labId && labs.data && labs.data.length) setLabId(String(labs.data[0].id)) }, [labs.data, labId])
  const lab = labs.data && labs.data.find((l) => String(l.id) === String(labId))
  const book = async (seatId) => {
    const r = await act(() => api('/bookings/seat', 'POST', { slot_id: slotId, seat_id: seatId }), (x) => `Booked seat ${x.seat || ''} — see My bookings`)
    if (r) setSeat(null)
  }
  return (
    <div className="stack">
      <Card title="1 · Choose a laboratory">
        <Loading state={labs}>{(ls) => ls.length ? (
          <div className="chip-row">
            {ls.map((l) => (
              <button key={l.id} className={`slot-chip ${String(l.id) === String(labId) ? 'on' : ''}`} onClick={() => { setLabId(String(l.id)); setSlotId(null) }}>
                <b>{l.name}</b><span>{l.location || 'Lab'} · {l.seat_count ? `${l.seat_count} seats` : 'no seat map'}</span>
                {l.equipment && <span>{l.equipment}</span>}
              </button>
            ))}
          </div>) : <Empty>No laboratories have been set up yet.</Empty>}
        </Loading>
      </Card>
      {labId && (
        <div className="grid-2">
          <Card title={`2 · Pick a time slot${lab ? ' in ' + lab.name : ''}`}>
            <Loading state={slots}>{(ss) => ss.length ? Object.entries(groupByDay(ss)).map(([day, list]) => (
              <div key={day} className="mb-3">
                <div className="eyebrow" style={{ marginBottom: 6 }}>{day}</div>
                <div className="chip-row">
                  {list.map((s) => (
                    <button key={s.id} data-slot={s.id} className={`slot-chip ${slotId === s.id ? 'on' : ''}`} disabled={s.remaining <= 0 && slotId !== s.id} onClick={() => setSlotId(s.id)}>
                      <b>{shortTime(s.start)}–{shortTime(s.end)}</b><span>{s.remaining}/{s.capacity} free</span>
                    </button>
                  ))}
                </div>
              </div>
            )) : <Empty>No upcoming open slots in this lab.</Empty>}</Loading>
          </Card>
          <Card title="3 · Choose your seat">
            {!slotId ? <Empty>Select a time slot to see the live seat map.</Empty> : (
              <Loading state={map}>{(m) => m && (
                <>
                  <SeatMap seats={m.seats} rows={m.rows} cols={m.cols} selected={seat ? [seat.id] : []} onToggle={(s) => setSeat(seat && seat.id === s.id ? null : s)} />
                  {m.queue_reserved > 0 && <Note tone="warn">{m.queue_reserved} seat(s) of this slot are protected for students waiting in the fairness queue. Bookable now: {m.bookable}.</Note>}
                  <div className="row-between mt-3">
                    <span className="small muted">{seat ? <>Selected <b className="mono">{seat.label}</b> · {fmt(m.slot.start)}</> : 'Click a green seat, or let the system pick one.'}</span>
                    <Row>
                      {m.seats.length > 0 && <Btn disabled={!seat || m.bookable <= 0} onClick={() => book(seat.id)}>Book seat {seat ? seat.label : ''}</Btn>}
                      <Btn alt disabled={m.bookable <= 0} onClick={() => book(null)}>{m.seats.length ? 'Any free seat' : 'Book a place'}</Btn>
                    </Row>
                  </div>
                  <details className="mt-3 small">
                    <summary className="cursor-pointer muted">Need an exception (over your limit, closed slot, special seat)?</summary>
                    <Row className="mt-2">
                      <Input className="flex-1" placeholder="Explain why (min. 10 characters)" value={why} onChange={(e) => setWhy(e.target.value)} aria-label="exception reason" />
                      <Btn alt onClick={() => act(async () => { const r = await api('/exceptions', 'POST', { slot_id: slotId, seat_id: seat ? seat.id : null, reason: why }); setWhy(''); return r }, 'Exceptional request sent to the administrator')}>Send request</Btn>
                    </Row>
                  </details>
                </>
              )}</Loading>
            )}
          </Card>
        </div>
      )}
      <MyExceptions toast={toast} />
    </div>
  )
}

function MyExceptions() {
  const act = useAction()
  const st = useData(() => api('/exceptions/mine'))
  return (
    <Loading state={st}>{(rows) => rows.length > 0 && (
      <Card title="My exceptional requests">
        <Table head={['#', 'Slot', 'Reason', 'Status', 'Admin note', '']} rows={rows.map((x) => (
          <tr key={x.id}><Td mono>{x.id}</Td><Td>{x.slot.lab} · {fmt(x.slot.start)}</Td><Td>{x.reason}</Td><Td><Status s={x.status} /></Td><Td>{x.admin_note}</Td>
            <Td>{x.status === 'pending' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/exceptions/${x.id}/cancel`, 'POST'), 'Request withdrawn')}>Withdraw</Btn>}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ================================================================== Fair queue: ranked request for the allocation round */
export function SlotsPage() {
  const act = useAction()
  const { toast } = useApp()
  const [picked, setPicked] = useState([])
  const [labFilter, setLabFilter] = useState('')
  const [alts, setAlts] = useState(null)
  const [opts, setOpts] = useState({ min: 0, equip: '', any: false })
  const st = useData(async () => {
    const [labs, slots, round, fair, wl] = await Promise.all([
      api('/labs'), api('/slots' + (labFilter ? `?lab_id=${labFilter}` : '')), api('/rounds/current'),
      api('/fairness/me'), api('/waitlist/position'),
    ])
    return { labs, slots, round, fair, wl }
  }, [labFilter])
  const toggle = (id) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const showAlts = async (id) => {
    try { setAlts({ id, list: await api(`/slots/${id}/alternatives`) }) } catch (e) { toast(e.message, true) }
  }
  return (
    <Loading state={st}>{({ labs, slots, round, fair, wl }) => (
      <div className="grid-2">
        <Card title="Current round & your priority">
          <p className="font-mono">{round ? `#${round.number} · next allocation ${fmt(round.deadline)}` : 'No open round'}</p>
          <div className="stat-grid my-3">
            <div className="stat"><div className="stat-value">{fair.missed_previous ? 'yes' : 'no'}</div><div className="stat-label">Missed previous round</div></div>
            <div className="stat"><div className="stat-value">{fair.consecutive_failures}</div><div className="stat-label">Consecutive failures</div></div>
            <div className="stat"><div className="stat-value">{fair.total_allocations}</div><div className="stat-label">Allocations</div></div>
          </div>
          <p className="text-mute small">
            Missed previous round: <b className="text-ink">{fair.missed_previous ? 'yes' : 'no'}</b> · consecutive failures:{' '}
            <b className="text-ink">{fair.consecutive_failures}</b> · allocations: <b className="text-ink">{fair.total_allocations}</b>
            {wl.position && <> · queue position <b className="text-ink">{wl.position}/{wl.of}</b></>}
          </p>
          <Note>Requests are allocated fairly by the scheduler (students who missed out recently go first), then a seat is assigned automatically.</Note>
          <p className="small">Click slots in order of preference (1 = best):</p>
          <p className="font-mono my-1" data-testid="picked">{picked.length ? picked.join(' → ') : '(none)'}</p>
          <div className="form-grid">
            <Field label="Min. minutes"><Input type="number" value={opts.min} onChange={(e) => setOpts({ ...opts, min: +e.target.value })} /></Field>
            <Field label="Equipment needed"><Input placeholder="gpu,python" value={opts.equip} onChange={(e) => setOpts({ ...opts, equip: e.target.value })} /></Field>
            <label className="text-sm"><input type="checkbox" checked={opts.any} onChange={(e) => setOpts({ ...opts, any: e.target.checked })} /> accept any compatible slot</label>
          </div>
          <Row className="mt-3">
            <Btn disabled={!picked.length && !opts.any} onClick={() => act(async () => {
              const r = await api('/requests', 'POST', { preferences: picked, min_duration_minutes: opts.min, required_equipment: opts.equip, accept_any: opts.any }, { 'Idempotency-Key': uuid() })
              setPicked([]); return r
            }, (r) => (r.created ? 'Request submitted' : 'You already have a request this round'))}>Submit request</Btn>
            <Btn alt onClick={() => setPicked([])}>Clear</Btn>
          </Row>
          {alts && (
            <div className="mt-3 border-t border-line pt-2">
              <b className="text-sm">Alternatives to slot {alts.id}</b>
              {alts.list.length ? alts.list.map((s) => (
                <div key={s.id} className="font-mono text-xs">#{s.id} {s.lab} · {fmt(s.start)} · {s.remaining} free <button className="underline" onClick={() => toggle(s.id)}>pick</button></div>
              )) : <Mute className="block text-sm">No conflict-free alternatives right now.</Mute>}
            </div>
          )}
        </Card>
        <Card title="Labs & available slots">
          <Row>
            <label className="text-sm">Lab{' '}
              <select className="field" value={labFilter} onChange={(e) => setLabFilter(e.target.value)} aria-label="lab filter">
                <option value="">All labs</option>
                {labs.map((l) => <option key={l.id} value={l.id}>{l.name}{l.equipment ? ` (${l.equipment})` : ''}</option>)}
              </select>
            </label>
          </Row>
          <Table head={['Pick', 'Lab', 'Start', 'End', 'Free', '']} rows={slots.map((s) => {
            const i = picked.indexOf(s.id)
            return (
              <tr key={s.id} className={i >= 0 ? 'bg-acc/10' : ''}>
                <Td mono>{i >= 0 ? i + 1 : ''}</Td><Td>{s.lab}</Td><Td>{fmt(s.start)}</Td><Td>{fmt(s.end)}</Td>
                <Td mono>{s.remaining}/{s.capacity}</Td>
                <Td><Btn alt className="btn-sm" onClick={() => toggle(s.id)}>{i >= 0 ? 'Unpick' : 'Pick'}</Btn> <Btn alt className="btn-sm" onClick={() => showAlts(s.id)}>Alternatives</Btn></Td>
              </tr>
            )
          })} />
        </Card>
      </div>
    )}</Loading>
  )
}

/* ================================================================== Requests + offers */
export function RequestsPage() {
  const act = useAction()
  const { toast } = useApp()
  const st = useData(() => api('/requests/mine'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="My requests">
        <Table head={['#', 'Round', 'Status', 'Preferred slots', '']} rows={rows.map((r) => (
          <tr key={r.id}>
            <Td>{r.id}</Td><Td>{r.round_id}</Td><Td><Status s={r.status} /></Td><Td mono>{r.preferences.join(', ')}</Td>
            <Td>
              <Btn alt className="btn-sm" onClick={async () => { try { toast((await api(`/requests/${r.id}/explanation`)).explanation) } catch (e) { toast(e.message, true) } }}>Why?</Btn>{' '}
              {r.status === 'waiting' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/requests/${r.id}/withdraw`, 'POST'), 'Request withdrawn')}>Withdraw</Btn>}
            </Td>
          </tr>
        ))} empty="No requests yet. Use “Fair queue” to rank slots for the next allocation round." />
      </Card>
    )}</Loading>
  )
}

export function OffersPage({ me, reloadMe }) {
  const act = useAction()
  const st = useData(() => api('/offers'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Waitlist offers">
        <Row>
          <label className="toggle"><input type="checkbox" checked={!!me.auto_accept} onChange={(e) => act(async () => { await api('/me/auto-accept', 'PUT', { enabled: e.target.checked }); await reloadMe() }, 'Preference saved')} /> Automatically accept offers for slots I'm waiting for</label>
        </Row>
        <Table head={['Slot', 'Status', 'Expires', '']} rows={rows.map((o) => (
          <tr key={o.id}>
            <Td>{o.slot.lab} · {fmt(o.slot.start)}</Td><Td><Status s={o.status} /></Td><Td>{fmt(o.expires_at)}</Td>
            <Td>{o.status === 'pending' && (<>
              <Btn className="btn-sm" onClick={() => act(() => api(`/offers/${o.id}/accept`, 'POST'), 'Offer accepted: booking confirmed')}>Accept</Btn>{' '}
              <Btn alt className="btn-sm" onClick={() => act(() => api(`/offers/${o.id}/decline`, 'POST'), 'Offer declined')}>Decline</Btn></>)}</Td>
          </tr>
        ))} empty="No offers. When a seat is released and you are first in the fairness queue, it is offered here." />
      </Card>
    )}</Loading>
  )
}

/* ================================================================== Bookings */
export function BookingsPage() {
  const act = useAction()
  const [show, setShow] = useState('upcoming')
  const st = useData(() => api('/bookings/mine'))
  const now = Date.now()
  const isPast = (b) => new Date(/Z$/.test(b.slot.end) ? b.slot.end : b.slot.end + 'Z').getTime() < now
  return (
    <Loading state={st}>{(rows) => {
      const up = rows.filter((b) => b.status === 'confirmed' && !isPast(b))
      const hist = rows.filter((b) => !(b.status === 'confirmed' && !isPast(b)))
      const list = show === 'upcoming' ? up : hist
      return (
        <Card title="Bookings & history">
          <Tabs value={show} onChange={setShow} tabs={[['upcoming', 'Upcoming', up.length], ['history', 'History', 0]]} />
          <Table head={['#', 'Lab', 'Start', 'Seat', 'Status', 'Source', 'Attendance', '']} rows={list.map((b) => (
            <tr key={b.id}>
              <Td mono>{b.id}</Td><Td>{b.slot.lab}</Td><Td>{fmt(b.slot.start)}</Td><Td mono>{b.seat || '—'}</Td><Td><Status s={b.status} /></Td>
              <Td><Badge tone="mute">{b.source.replace('_', ' ')}</Badge></Td>
              <Td>{b.presence ? <Status s={b.presence} /> : <span className="small muted">{b.attendance_state}</span>}</Td>
              <Td>{b.status === 'confirmed' && (<Row className="!my-0">
                {['requested', 'at_risk'].includes(b.attendance_state) && <Btn className="btn-sm" onClick={() => act(() => api(`/bookings/${b.id}/confirm`, 'POST'), 'Attendance confirmed')}>Confirm attendance</Btn>}
                {!b.presence && <Btn alt className="btn-sm" onClick={() => act(() => api(`/bookings/${b.id}/checkin`, 'POST'), 'Checked in')}>Check in</Btn>}
                {!b.team_request_id && !b.team_booking_id ? <>
                  <Btn alt className="btn-sm" onClick={() => window.confirm('Cancel this booking? The seat goes to the next student in the fairness queue.') && act(() => api(`/bookings/${b.id}/cancel`, 'POST'), 'Booking cancelled')}>Cancel</Btn>
                  {!b.listed && <Btn alt className="btn-sm" onClick={() => act(() => api('/exchange/listings', 'POST', { booking_id: b.id }), 'Listed in the exchange marketplace')}>List for exchange</Btn>}
                  {b.listed && <Badge tone="info">listed</Badge>}
                </> : <Mute className="small">team booking</Mute>}
              </Row>)}</Td>
            </tr>
          ))} empty={show === 'upcoming' ? 'No upcoming bookings.' : 'No past or cancelled bookings.'} />
        </Card>
      )
    }}</Loading>
  )
}

/* ================================================================== TeamSync */
function TeamAdmin({ t, meId }) {
  const act = useAction()
  const [email, setEmail] = useState('')
  const leader = t.leader_id === meId
  const members = useData(() => api(`/teams/${t.id}/members`), [t.id])
  return (
    <div className="list-card">
      <div className="row-between">
        <div><b>{t.name}</b> <Mute className="font-mono text-xs">#{t.id} · {t.members.length} member(s){leader ? ' · you lead' : ''}</Mute></div>
        <Status s={t.my_status === 'member' ? 'active' : t.my_status} />
      </div>
      {t.my_status === 'invited' && (
        <Row>
          <Btn className="btn-sm" onClick={() => act(() => api(`/teams/${t.id}/accept`, 'POST'), 'Joined team')}>Accept invite</Btn>
          <Btn alt className="btn-sm" onClick={() => act(() => api(`/teams/${t.id}/decline`, 'POST'), 'Invite declined')}>Decline</Btn>
        </Row>
      )}
      <Loading state={members}>{(ms) => (
        <div className="chip-row my-2">{ms.map((m) => (
          <span key={m.id} className="badge badge-mute" style={{ textTransform: 'none' }}>{m.name}{m.status === 'invited' ? ' (invited)' : ''}{m.id === t.leader_id ? ' ★' : ''}
            {leader && m.id !== meId && <button className="ml-1" title="remove" aria-label={`remove ${m.name}`} onClick={() => window.confirm(`Remove ${m.name}?`) && act(() => api(`/teams/${t.id}/remove`, 'POST', { student_id: m.id }), 'Member removed')}>✕</button>}
          </span>))}</div>
      )}</Loading>
      {leader && (
        <Row>
          <Input placeholder="classmate@university.edu" aria-label={`invite email for ${t.name}`} value={email} onChange={(e) => setEmail(e.target.value)} />
          <Btn alt className="btn-sm" onClick={() => act(async () => { await api(`/teams/${t.id}/invite`, 'POST', { email }); setEmail('') }, 'Invitation sent')}>Invite</Btn>
        </Row>
      )}
    </div>
  )
}

function useLeaderTeams(teams, meId) { return teams.filter((t) => t.leader_id === meId && t.my_status === 'member') }

function ConsecutiveWorkflow({ teams, meId }) {
  const act = useAction()
  const mine = useLeaderTeams(teams, meId)
  const [teamId, setTeamId] = useState('')
  const [labId, setLabId] = useState('')
  const [sel, setSel] = useState([])
  const [mode, setMode] = useState('now')
  const labs = useData(() => api('/labs'))
  const slots = useData(() => (labId ? api(`/slots?lab_id=${labId}`) : Promise.resolve([])), [labId])
  const team = mine.find((t) => String(t.id) === String(teamId)) || mine[0]
  const size = team ? team.members.length : 0
  const ordered = useMemo(() => (slots.data || []).filter((s) => sel.includes(s.id)).sort((a, b) => a.start.localeCompare(b.start)), [slots.data, sel])
  const contiguous = ordered.every((s, i) => i === 0 || ordered[i - 1].end === s.start)
  if (!mine.length) return <Empty>Only a team leader can book. Create a team (or ask your leader) first.</Empty>
  return (
    <div className="grid-2">
      <Card title="Consecutive time slots">
        <Note>Every member gets a seat in <b>every</b> selected slot, back-to-back with no gaps — or nothing is booked at all. Members keep the same seat across the block when possible.</Note>
        <div className="form-grid">
          <Field label="Team"><Select aria-label="consecutive team" value={team ? team.id : ''} onChange={(e) => setTeamId(e.target.value)}>{mine.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.members.length})</option>)}</Select></Field>
          <Field label="Laboratory"><Select aria-label="consecutive lab" value={labId} onChange={(e) => { setLabId(e.target.value); setSel([]) }}>
            <option value="">choose…</option>{(labs.data || []).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        </div>
        <Tabs value={mode} onChange={setMode} tabs={[['now', 'Book now (atomic)'], ['round', 'Queue in fairness round']]} />
        {labId && <Loading state={slots}>{(ss) => Object.entries(groupByDay(ss)).map(([day, list]) => (
          <div key={day} className="mb-2"><div className="eyebrow" style={{ marginBottom: 5 }}>{day}</div>
            <div className="chip-row">{list.map((s) => (
              <button key={s.id} data-cslot={s.id} className={`slot-chip ${sel.includes(s.id) ? 'on' : ''}`} onClick={() => setSel((p) => (p.includes(s.id) ? p.filter((x) => x !== s.id) : [...p, s.id]))}>
                <b>{shortTime(s.start)}–{shortTime(s.end)}</b><span>{s.remaining}/{s.capacity} free {s.remaining < size ? '· too few' : ''}</span>
              </button>))}</div></div>
        ))}</Loading>}
      </Card>
      <Card title="Review & confirm">
        {!ordered.length ? <Empty>Select one or more adjacent slots.</Empty> : (
          <>
            <dl className="kv">
              <dt>Team size</dt><dd>{size} member(s)</dd>
              <dt>Block</dt><dd>{fmt(ordered[0].start)} → {shortTime(ordered[ordered.length - 1].end)} ({ordered.length} slot{ordered.length > 1 ? 's' : ''})</dd>
              <dt>Seats needed</dt><dd>{size * ordered.length}</dd>
            </dl>
            {!contiguous && <Note tone="bad">The selected slots have a gap — consecutive bookings must be back-to-back.</Note>}
            {mode === 'now' ? (
              <Btn className="mt-3" disabled={!contiguous} onClick={() => act(async () => { const r = await api(`/teams/${team.id}/book/consecutive`, 'POST', { slot_ids: ordered.map((s) => s.id) }, { 'Idempotency-Key': uuid() }); setSel([]); return r }, (r) => `Team block booked: ${r.slots.length} slot(s) for ${r.members.length} members`)}>Book block for the team</Btn>
            ) : (
              <Btn className="mt-3" disabled={!contiguous} onClick={() => act(async () => { const r = await api(`/teams/${team.id}/requests`, 'POST', { start_slot_ids: [ordered[0].id], consecutive_slots: ordered.length }, { 'Idempotency-Key': uuid() }); setSel([]); return r }, 'Team request queued for the next allocation round')}>Queue block in the fairness round</Btn>
            )}
          </>
        )}
      </Card>
    </div>
  )
}

function NearbyWorkflow({ teams, meId }) {
  const act = useAction()
  const mine = useLeaderTeams(teams, meId)
  const [teamId, setTeamId] = useState('')
  const [labId, setLabId] = useState('')
  const [slotId, setSlotId] = useState(null)
  const [picked, setPicked] = useState([])
  const [nearby, setNearby] = useState(false)
  const labs = useData(() => api('/labs'))
  const slots = useData(() => (labId ? api(`/slots?lab_id=${labId}`) : Promise.resolve([])), [labId])
  const team = mine.find((t) => String(t.id) === String(teamId)) || mine[0]
  const map = useData(() => (slotId ? api(`/slots/${slotId}/seats`) : Promise.resolve(null)), [slotId])
  const pv = useData(() => (slotId && team ? api(`/teams/${team.id}/nearby/preview?slot_id=${slotId}&allow_nearby=${nearby}`) : Promise.resolve(null)), [slotId, team && team.id, nearby])
  useEffect(() => setPicked([]), [slotId])
  if (!mine.length) return <Empty>Only a team leader can book. Create a team (or ask your leader) first.</Empty>
  const size = team.members.length
  return (
    <div className="grid-2">
      <Card title="Nearby seats — one lab, one time slot">
        <Note>The system finds {size} <b>adjacent</b> free seats (seat-grid adjacency + BFS over free seats, most compact group wins). You can also click seats yourself; they must touch each other.</Note>
        <div className="form-grid">
          <Field label="Team"><Select aria-label="nearby team" value={team.id} onChange={(e) => setTeamId(e.target.value)}>{mine.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.members.length})</option>)}</Select></Field>
          <Field label="Laboratory"><Select aria-label="nearby lab" value={labId} onChange={(e) => { setLabId(e.target.value); setSlotId(null) }}>
            <option value="">choose…</option>{(labs.data || []).filter((l) => l.seat_count > 0).map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</Select></Field>
        </div>
        {labId && <Loading state={slots}>{(ss) => Object.entries(groupByDay(ss)).map(([day, list]) => (
          <div key={day} className="mb-2 mt-2"><div className="eyebrow" style={{ marginBottom: 5 }}>{day}</div>
            <div className="chip-row">{list.map((s) => (
              <button key={s.id} data-nslot={s.id} className={`slot-chip ${slotId === s.id ? 'on' : ''}`} onClick={() => setSlotId(s.id)}>
                <b>{shortTime(s.start)}–{shortTime(s.end)}</b><span>{s.remaining}/{s.capacity} free</span></button>))}</div></div>
        ))}</Loading>}
      </Card>
      <Card title="Seat map">
        {!slotId ? <Empty>Pick a lab and slot.</Empty> : <Loading state={map}>{(m) => m && (
          <>
            <SeatMap seats={m.seats} rows={m.rows} cols={m.cols} selected={picked} highlight={picked.length ? [] : ((pv.data && pv.data.seat_ids) || [])}
              onToggle={(s) => setPicked((p) => (p.includes(s.id) ? p.filter((x) => x !== s.id) : p.length < size ? [...p, s.id] : p))} />
            <label className="toggle mt-3"><input type="checkbox" checked={nearby} onChange={(e) => setNearby(e.target.checked)} /> Accept seats that are close but not touching</label>
            {pv.data && (pv.data.seat_ids
              ? <Note tone="ok">Suggested ({pv.data.mode}): <b className="mono">{pv.data.labels.join(', ')}</b></Note>
              : <Note tone="bad">No group of {size} {nearby ? 'nearby' : 'adjacent'} free seats. Largest free group: {pv.data.largest_free_group}.</Note>)}
            <Row className="mt-2">
              <Btn disabled={picked.length > 0 ? picked.length !== size : !(pv.data && pv.data.seat_ids)} onClick={() => act(async () => {
                const r = await api(`/teams/${team.id}/book/nearby`, 'POST', { slot_id: slotId, seat_ids: picked, allow_nearby: nearby }, { 'Idempotency-Key': uuid() }); setPicked([]); return r
              }, (r) => `Team seated: ${r.members.map((x) => x.seat).join(', ')}`)}>{picked.length ? `Book my ${picked.length}/${size} picked seats` : 'Book suggested seats'}</Btn>
              {picked.length > 0 && <Btn alt onClick={() => setPicked([])}>Clear picks</Btn>}
            </Row>
          </>
        )}</Loading>}
      </Card>
    </div>
  )
}

function TeamBookingsList({ meId }) {
  const act = useAction()
  const st = useData(async () => ({ direct: await api('/teams/bookings/mine'), reqs: await api('/teams/requests/mine') }))
  return (
    <Loading state={st}>{({ direct, reqs }) => (
      <div className="grid-2">
        <Card title="Team bookings (instant)">
          {direct.length ? direct.map((tb) => (
            <div key={tb.id} className="list-card">
              <div className="row-between"><b>{tb.team} · <Badge tone="info">{tb.kind}</Badge></b><Status s={tb.status} /></div>
              <div className="small muted mt-1">{tb.slots.map((s) => `${s.lab} ${fmt(s.start)}`).join(' → ')}</div>
              <div className="chip-row mt-2">{tb.members.map((m) => <span key={m.id} className="badge badge-mute" style={{ textTransform: 'none' }}>{m.name}: {m.seat || '—'}</span>)}</div>
              {tb.status === 'confirmed' && tb.leader_id === meId && <Btn alt className="btn-sm mt-2" onClick={() => window.confirm('Cancel the whole team booking?') && act(() => api(`/teams/bookings/${tb.id}/cancel`, 'POST'), 'Team booking cancelled')}>Cancel team booking</Btn>}
            </div>)) : <Empty>No instant team bookings yet.</Empty>}
        </Card>
        <Card title="Team requests (fairness round)">
          <Table head={['#', 'Team', 'Status', 'Block', '']} rows={reqs.map((r) => (
            <tr key={r.id}><Td>{r.id}</Td><Td>{r.team_id}</Td><Td><Status s={r.status} /></Td><Td mono>{r.start_slot_ids.join(',')} × {r.consecutive_slots}</Td>
              <Td>{r.status === 'allocated' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/teams/requests/${r.id}/cancel`, 'POST'), 'Team booking cancelled')}>Cancel booking</Btn>}
                {r.status === 'waiting' && <Btn alt className="btn-sm" onClick={() => act(() => api(`/teams/requests/${r.id}/withdraw`, 'POST'), 'Request withdrawn')}>Withdraw</Btn>}</Td></tr>
          ))} empty="No queued team requests." />
        </Card>
      </div>
    )}</Loading>
  )
}

export function TeamsPage({ me }) {
  const act = useAction()
  const [name, setName] = useState('')
  const [tab, setTab] = useState('teams')
  const st = useData(() => api('/teams/mine'))
  return (
    <Loading state={st}>{(teams) => (
      <div className="stack">
        <Tabs value={tab} onChange={setTab} tabs={[['teams', 'My teams'], ['consecutive', 'Consecutive slots'], ['nearby', 'Nearby seats'], ['bookings', 'Team bookings']]} />
        {tab === 'teams' && (
          <Card title="TeamSync: teams">
            <Row><Input placeholder="new team name" aria-label="new team name" value={name} onChange={(e) => setName(e.target.value)} />
              <Btn disabled={!name.trim()} onClick={() => act(async () => { await api('/teams', 'POST', { name }); setName('') }, 'Team created')}>Create team</Btn></Row>
            {teams.length ? teams.map((t) => <TeamAdmin key={t.id} t={t} meId={me.id} />) : <Empty>You are not in a team yet.</Empty>}
          </Card>
        )}
        {tab === 'consecutive' && <ConsecutiveWorkflow teams={teams} meId={me.id} />}
        {tab === 'nearby' && <NearbyWorkflow teams={teams} meId={me.id} />}
        {tab === 'bookings' && <TeamBookingsList meId={me.id} />}
      </div>
    )}</Loading>
  )
}

/* ================================================================== FlexiSlot */
export function ExchangePage() {
  const act = useAction()
  const { toast } = useApp()
  const [tab, setTab] = useState('market')
  const st = useData(async () => {
    const [listings, cycles, history, pending, bookings, myList, all, slots] = await Promise.all([
      api('/exchange/listings'), api('/exchange/cycles'), api('/exchange/history'), api('/exchange/pending'), api('/bookings/mine'),
      api('/exchange/listings/mine').catch(() => []), api('/exchange/mine').catch(() => []), api('/slots').catch(() => []),
    ])
    return { listings, cycles: cycles.cycles, history, pending, myList, all, slots, mine: bookings.filter((b) => b.status === 'confirmed' && !b.team_request_id && !b.team_booking_id) }
  })
  const [mineSel, setMineSel] = useState({})
  const [listFor, setListFor] = useState('')
  const [wanted, setWanted] = useState([])
  const report = (r) => toast(`Exchange ${r.id}: ${r.status}${r.failure_reason ? ' — ' + r.failure_reason : ''}`, r.status === 'failed')
  return (
    <Loading state={st}>{({ listings, cycles, history, pending, mine, myList, all, slots }) => (
      <div className="stack">
        <Tabs value={tab} onChange={setTab} tabs={[['market', 'Marketplace'], ['pending', 'Awaiting consent', pending.filter((e) => !e.i_consented).length], ['cycles', 'Circular exchanges', cycles.length], ['list', 'My listings'], ['history', 'History']]} />
        {tab === 'market' && (
          <Card title="FlexiSlot marketplace">
            <Note>Swap one of your bookings with a booking another student listed. Nothing moves until both of you consent; the swap is then executed atomically (slot <i>and</i> seat).</Note>
            <Table head={['Booking', 'Slot', 'Wants', 'Swap with']} rows={listings.map((l) => (
              <tr key={l.listing_id}>
                <Td mono>{l.booking_id}</Td><Td>{l.slot.lab} · {fmt(l.slot.start)}</Td><Td className="small">{l.wanted_slot_ids.length ? `slots ${l.wanted_slot_ids.join(', ')}` : 'any compatible'}</Td>
                <Td>
                  <select className="field" aria-label={`my booking for ${l.booking_id}`} value={mineSel[l.booking_id] || ''} onChange={(e) => setMineSel({ ...mineSel, [l.booking_id]: e.target.value })}>
                    <option value="">my booking…</option>
                    {mine.map((m) => <option key={m.id} value={m.id}>#{m.id} {fmt(m.slot.start)}</option>)}
                  </select>{' '}
                  <Btn className="btn-sm" disabled={!mineSel[l.booking_id]} onClick={() => act(() => api('/exchange/request', 'POST', { my_booking_id: +mineSel[l.booking_id], target_booking_id: l.booking_id }), 'Exchange requested; waiting for the other student')}>Request</Btn>
                </Td>
              </tr>
            ))} empty="No listings from other students." />
          </Card>
        )}
        {(tab === 'pending' || tab === 'market') && (
          <Card title="Proposals awaiting consent">
            {pending.length ? pending.map((e) => (
              <div key={e.id} className="list-card">
                <div className="row-between"><b>Exchange #{e.id} <Tag>{e.kind}</Tag></b><span className="small muted">{e.consented ?? e.consents.length}/{e.participants ?? e.booking_ids.length} consented · expires {fmt(e.expires_at)}</span></div>
                {e.you_give && <div className="small mt-1">You give <b>{e.you_give.lab} {fmt(e.you_give.start)}</b> and get <b>{e.you_get.lab} {fmt(e.you_get.start)}</b></div>}
                <div className="font-mono text-xs text-mute">bookings {e.booking_ids.join(' → ')} · {e.slots.map((s) => `${s.lab} ${fmt(s.start)}`).join('  ⇒  ')}</div>
                {e.i_consented ? <Row><Mute className="small">You consented; waiting for others.</Mute>
                  {e.i_proposed && <Btn alt className="btn-sm" onClick={() => act(() => api(`/exchange/${e.id}/cancel`, 'POST'), 'Proposal withdrawn')}>Withdraw proposal</Btn>}</Row> : (
                  <Row>
                    <Btn className="btn-sm" onClick={() => act(async () => { const r = await api(`/exchange/${e.id}/consent`, 'POST'); report(r); return r })}>Consent</Btn>
                    <Btn alt className="btn-sm" onClick={() => act(() => api(`/exchange/${e.id}/reject`, 'POST'), 'Exchange rejected')}>Reject</Btn>
                  </Row>
                )}
              </div>
            )) : <Mute className="text-sm">None.</Mute>}
          </Card>
        )}
        {tab === 'cycles' && (
          <Card title="Circular exchanges (3+ students)">
            <Note>Detected as directed cycles in the exchange graph: each listed booking points to the bookings whose slot its owner would accept. Every participant must consent.</Note>
            {cycles.length ? cycles.map((c) => (
              <Row key={c.join()}>
                <span className="font-mono">{c.join(' → ')} → {c[0]}</span><Badge tone="info">{c.length}-way</Badge>
                <Btn alt className="btn-sm" onClick={() => act(() => api('/exchange/cycles/propose', 'POST', { booking_ids: c }), 'Cycle proposed; every participant must consent')}>Propose</Btn>
              </Row>
            )) : <Mute className="text-sm">No circular exchange involving you was detected. List a booking and say which slots you would accept.</Mute>}
          </Card>
        )}
        {tab === 'list' && (
          <div className="grid-2">
            <Card title="List a booking">
              <Field label="My booking"><Select aria-label="booking to list" value={listFor} onChange={(e) => setListFor(e.target.value)}>
                <option value="">choose…</option>{mine.map((m) => <option key={m.id} value={m.id}>#{m.id} {m.slot.lab} {fmt(m.slot.start)}</option>)}</Select></Field>
              <p className="small mt-3 mb-1"><b>Slots I would accept</b> <span className="muted">(none selected = any compatible slot)</span></p>
              <div className="chip-row" style={{ maxHeight: 220, overflow: 'auto' }}>{slots.map((s) => (
                <button key={s.id} className={`slot-chip ${wanted.includes(s.id) ? 'on' : ''}`} onClick={() => setWanted((w) => (w.includes(s.id) ? w.filter((x) => x !== s.id) : [...w, s.id]))}>
                  <b>{s.lab}</b><span>{fmt(s.start)}</span></button>))}</div>
              <Btn className="mt-3" disabled={!listFor} onClick={() => act(async () => { const r = await api('/exchange/listings', 'POST', { booking_id: +listFor, wanted_slot_ids: wanted }); setWanted([]); setListFor(''); return r }, 'Listed for exchange')}>List booking</Btn>
            </Card>
            <Card title="My active listings">
              {myList.length ? myList.map((l) => (
                <div key={l.listing_id} className="list-card row-between">
                  <div><b>#{l.booking_id}</b> {l.slot.lab} · {fmt(l.slot.start)}<div className="small muted">wants: {l.wanted.length ? l.wanted.map((w) => `${w.lab} ${fmt(w.start)}`).join('; ') : 'any compatible slot'}</div></div>
                  <Btn alt className="btn-sm" onClick={() => act(() => api(`/exchange/listings/${l.booking_id}`, 'DELETE'), 'Listing removed')}>Unlist</Btn>
                </div>)) : <Empty>No active listings.</Empty>}
            </Card>
          </div>
        )}
        {tab === 'history' && (
          <div className="grid-2">
            <Card title="Executed exchanges">
              <Table head={['Exchange', 'Booking', 'From', 'To']} rows={history.map((h) => (
                <tr key={h.exchange_id + '-' + h.booking_id}><Td mono>{h.exchange_id}</Td><Td mono>{h.booking_id}</Td>
                  <Td>{h.old_slot ? `${h.old_slot.lab} ${fmt(h.old_slot.start)}` : h.old_slot_id}</Td><Td>{h.new_slot ? `${h.new_slot.lab} ${fmt(h.new_slot.start)}` : h.new_slot_id}</Td></tr>
              ))} />
            </Card>
            <Card title="All proposals">
              <Table head={['#', 'Kind', 'Bookings', 'Status', 'Reason']} rows={all.map((e) => (
                <tr key={e.id}><Td mono>{e.id}</Td><Td>{e.kind}</Td><Td mono>{e.booking_ids.join('→')}</Td><Td><Status s={e.status} /></Td><Td className="small">{e.failure_reason || ''}</Td></tr>
              ))} />
            </Card>
          </div>
        )}
      </div>
    )}</Loading>
  )
}

/* ================================================================== GPU training */
export function GpuPage() {
  const act = useAction()
  usePoll(2500)
  const meta = useData(() => api('/gpu/templates'), [])
  const jobs = useData(() => api('/gpu/jobs/mine'))
  const cluster = useData(() => api('/gpu/cluster'))
  const [f, setF] = useState({ name: '', template: 'mlp_classifier', gpus: 1, memory_mb: 1024, max_runtime_minutes: 30, params: {} })
  const [open, setOpen] = useState(null)
  const detail = useData(() => (open ? api(`/gpu/jobs/${open}`) : Promise.resolve(null)), [open])
  const tpl = meta.data && meta.data.templates[f.template]
  return (
    <div className="stack">
      <div className="grid-2">
        <Card title="Submit a background training job">
          <Loading state={meta}>{(m) => (
            <>
              <Note>Jobs run on the GPU runner in their own isolated process and keep running after you log out. The web app is never slowed down by training.</Note>
              <div className="form-grid">
                <Field label="Job name"><Input aria-label="job name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="spiral-mlp" /></Field>
                <Field label="Template"><Select aria-label="template" value={f.template} onChange={(e) => setF({ ...f, template: e.target.value, params: {} })}>
                  {Object.entries(m.templates).map(([k, v]) => <option key={k} value={k}>{v.title}</option>)}</Select></Field>
                <Field label="Devices" hint={`max ${m.limits.gpu_max_gpus_per_job} · largest node ${m.capacity.max_per_node}`}><Input type="number" min="1" aria-label="devices" value={f.gpus} onChange={(e) => setF({ ...f, gpus: +e.target.value })} /></Field>
                <Field label="Runtime limit (min)"><Input type="number" aria-label="runtime limit" value={f.max_runtime_minutes} onChange={(e) => setF({ ...f, max_runtime_minutes: +e.target.value })} /></Field>
                <Field label="Memory (MB)"><Input type="number" aria-label="memory" value={f.memory_mb} onChange={(e) => setF({ ...f, memory_mb: +e.target.value })} /></Field>
                {tpl && Object.entries(tpl.params).filter(([k]) => k !== 'seed').map(([k, p]) => (
                  <Field key={k} label={k} hint={`${p.min}–${p.max}`}><Input aria-label={`param ${k}`} value={f.params[k] ?? p.default} onChange={(e) => setF({ ...f, params: { ...f.params, [k]: e.target.value === '' ? '' : +e.target.value } })} /></Field>
                ))}
              </div>
              {m.capacity.max_per_node === 0 && <Note tone="warn">No training device is online. Ask the administrator to start a GPU runner.</Note>}
              <Btn className="mt-3" disabled={m.capacity.max_per_node === 0} onClick={() => act(() => api('/gpu/jobs', 'POST', f, { 'Idempotency-Key': uuid() }), (r) => `Job #${r.id} queued`)}>Submit job</Btn>
            </>
          )}</Loading>
        </Card>
        <Card title="Cluster">
          <Loading state={cluster}>{(c) => (
            <>
              <Row><Badge tone="info">{c.queued} queued</Badge><Badge tone="ok">{c.running} running</Badge></Row>
              <Table head={['Device', 'Node', 'Kind', 'Pool', 'Status', 'Use']} rows={c.devices.map((d) => (
                <tr key={d.id}><Td>{d.name}</Td><Td mono className="small">{d.node}</Td><Td><Badge tone={d.kind === 'cuda' ? 'ok' : 'mute'}>{d.kind}</Badge></Td><Td>{d.pool}</Td><Td><Status s={d.status} /></Td><Td>{d.job_id ? <Badge tone="info">busy</Badge> : <Badge tone="mute">idle</Badge>}</Td></tr>
              ))} empty="No devices registered." />
              {c.devices.some((d) => d.kind === 'cpu') && <p className="small muted mt-2">“cpu” devices are CPU execution slots on a node without a GPU — shown honestly, not as GPUs.</p>}
            </>
          )}</Loading>
        </Card>
      </div>
      <Card title="My jobs">
        <Loading state={jobs}>{(rows) => (
          <Table head={['#', 'Name', 'Template', 'Status', 'Progress', 'Metrics', 'Submitted', '']} rows={rows.map((j) => (
            <tr key={j.id}>
              <Td mono>{j.id}</Td><Td>{j.name}</Td><Td className="small">{j.template}</Td>
              <Td><Status s={j.status} />{j.queue_position && <span className="small muted"> #{j.queue_position}</span>}</Td>
              <Td><Progress value={j.progress} label={`job ${j.id} progress`} /><span className="small muted">{Math.round(j.progress * 100)}%</span></Td>
              <Td className="small mono">{j.metrics && j.metrics.loss !== undefined ? `loss ${(+j.metrics.loss).toFixed(3)} · acc ${(+j.metrics.accuracy).toFixed(3)}` : ''}</Td>
              <Td className="small">{fmt(j.submitted_at)}</Td>
              <Td><Row className="!my-0"><Btn alt className="btn-sm" onClick={() => setOpen(open === j.id ? null : j.id)}>{open === j.id ? 'Hide' : 'Details'}</Btn>
                {['queued', 'running'].includes(j.status) && !j.cancel_requested && <Btn alt className="btn-sm" onClick={() => act(() => api(`/gpu/jobs/${j.id}/cancel`, 'POST'), 'Cancellation requested')}>Cancel</Btn>}</Row></Td>
            </tr>
          ))} empty="No training jobs yet." />
        )}</Loading>
        {open && <Loading state={detail}>{(d) => d && (
          <div className="mt-3">
            <dl className="kv"><dt>Devices</dt><dd>{d.devices.map((x) => `${x.name} (${x.kind})`).join(', ') || '—'}</dd><dt>Node</dt><dd>{d.node || '—'}</dd>
              <dt>Started / finished</dt><dd>{fmt(d.started_at) || '—'} / {fmt(d.finished_at) || '—'}</dd><dt>Error</dt><dd>{d.error || '—'}</dd></dl>
            <div className="logbox mt-2" aria-label="job log">{d.log || '(no output yet)'}</div>
          </div>
        )}</Loading>}
      </Card>
    </div>
  )
}

/* ================================================================== Timetable */
export function TimetablePage() {
  const act = useAction()
  const [f, setF] = useState({ start: '', end: '', title: '' })
  const [csv, setCsv] = useState('')
  const st = useData(() => api('/timetable'))
  return (
    <Loading state={st}>{(rows) => (
      <div className="grid-2">
        <Card title="Add an unavailable period">
          <div className="form-grid">
            <Field label="Start"><Input type="datetime-local" aria-label="start" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} /></Field>
            <Field label="End"><Input type="datetime-local" aria-label="end" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} /></Field>
            <Field label="Title"><Input placeholder="Lecture" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
          </div>
          <Btn className="mt-3" disabled={!f.start || !f.end} onClick={() => act(() => api('/timetable', 'POST', { start: toUtcIso(f.start), end: toUtcIso(f.end), title: f.title }), 'Period added')}>Add</Btn>
          <h3 className="font-bold mt-5 mb-1 text-sm">CSV import (UTC)</h3>
          <textarea className="field w-full" rows={3} placeholder={'title,start,end\nMath,2026-12-01T10:00,2026-12-01T11:00'} value={csv} onChange={(e) => setCsv(e.target.value)} />
          <Btn alt className="mt-2" onClick={() => act(() => api('/timetable/csv', 'POST', { csv }), (r) => `Imported ${r.imported} rows`)}>Import CSV</Btn>
        </Card>
        <Card title="Unavailable periods (lectures, exams…)">
          <Table head={['Title', 'Start', 'End', '']} rows={rows.map((r) => (
            <tr key={r.id}><Td>{r.title}</Td><Td>{fmt(r.start_time)}</Td><Td>{fmt(r.end_time)}</Td>
              <Td><Btn alt className="btn-sm" onClick={() => act(() => api(`/timetable/${r.id}`, 'DELETE'), 'Removed')}>Delete</Btn></Td></tr>
          ))} />
        </Card>
      </div>
    )}</Loading>
  )
}

/* ================================================================== Notifications */
export function NotificationsPage() {
  const act = useAction()
  const st = useData(() => api('/notifications'))
  useEffect(() => { api('/notifications/read-all', 'POST').catch(() => {}) }, [])
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Notifications (live)">
        <Row><Btn alt className="btn-sm" onClick={() => act(() => api('/notifications/read-all', 'POST'), 'All marked as read')}>Mark all read</Btn></Row>
        <Table head={['When', 'Type', 'Message']} rows={rows.slice().reverse().map((n) => (
          <tr key={n.id}><Td mono className="small">{fmt(n.created_at)}</Td><Td><Badge tone={n.read_at ? 'mute' : 'info'}>{n.type.replace(/_/g, ' ')}</Badge></Td><Td>{n.message}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}
