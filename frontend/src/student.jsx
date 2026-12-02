import { useState } from 'react'
import { api, fmt, toUtcIso, uuid } from './api'
import { Btn, Card, Input, Loading, Mute, Row, Table, Tag, Td, useAction, useApp, useData } from './ui'

/* ------------------------------------------------------------------ Slots & request */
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
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="Current round & your priority">
          <p className="font-mono">{round ? `#${round.number} · deadline ${fmt(round.deadline)}` : 'No open round'}</p>
          <p className="text-mute my-2">
            Missed previous round: <b className="text-ink">{fair.missed_previous ? 'yes' : 'no'}</b> · consecutive failures:{' '}
            <b className="text-ink">{fair.consecutive_failures}</b> · allocations: <b className="text-ink">{fair.total_allocations}</b>
            {wl.position && <> · queue position <b className="text-ink">{wl.position}/{wl.of}</b></>}
          </p>
          <p>Click slots in order of preference (1 = best):</p>
          <p className="font-mono my-1" data-testid="picked">{picked.length ? picked.join(' → ') : '(none)'}</p>
          <Row>
            <label className="text-sm">min minutes <Input type="number" className="w-20" value={opts.min} onChange={(e) => setOpts({ ...opts, min: +e.target.value })} /></label>
            <label className="text-sm">equipment <Input placeholder="gpu,python" value={opts.equip} onChange={(e) => setOpts({ ...opts, equip: e.target.value })} /></label>
            <label className="text-sm"><input type="checkbox" checked={opts.any} onChange={(e) => setOpts({ ...opts, any: e.target.checked })} /> accept any compatible slot</label>
          </Row>
          <Row>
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
                <Td><Btn alt onClick={() => toggle(s.id)}>{i >= 0 ? 'Unpick' : 'Pick'}</Btn> <Btn alt onClick={() => showAlts(s.id)}>Alternatives</Btn></Td>
              </tr>
            )
          })} />
        </Card>
      </div>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Requests */
export function RequestsPage() {
  const act = useAction()
  const { toast } = useApp()
  const st = useData(() => api('/requests/mine'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="My requests">
        <Table head={['#', 'Round', 'Status', 'Preferred slots', '']} rows={rows.map((r) => (
          <tr key={r.id}>
            <Td>{r.id}</Td><Td>{r.round_id}</Td><Td><Tag>{r.status}</Tag></Td><Td mono>{r.preferences.join(', ')}</Td>
            <Td>
              <Btn alt onClick={async () => { try { toast((await api(`/requests/${r.id}/explanation`)).explanation) } catch (e) { toast(e.message, true) } }}>Why?</Btn>{' '}
              {r.status === 'waiting' && <Btn alt onClick={() => act(() => api(`/requests/${r.id}/withdraw`, 'POST'), 'Request withdrawn')}>Withdraw</Btn>}
            </Td>
          </tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Bookings / history */
export function BookingsPage() {
  const act = useAction()
  const st = useData(() => api('/bookings/mine'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Bookings & history">
        <Table head={['#', 'Lab', 'Start', 'Status', 'Source', 'Attendance', '']} rows={rows.map((b) => (
          <tr key={b.id}>
            <Td>{b.id}</Td><Td>{b.slot.lab}</Td><Td>{fmt(b.slot.start)}</Td><Td><Tag>{b.status}</Tag></Td><Td>{b.source}</Td><Td>{b.attendance_state}</Td>
            <Td>{b.status === 'confirmed' && (<>
              {['requested', 'at_risk'].includes(b.attendance_state) && <Btn onClick={() => act(() => api(`/bookings/${b.id}/confirm`, 'POST'), 'Attendance confirmed')}>Confirm attendance</Btn>}{' '}
              {!b.team_request_id && <>
                <Btn alt onClick={() => window.confirm('Cancel this booking?') && act(() => api(`/bookings/${b.id}/cancel`, 'POST'), 'Booking cancelled')}>Cancel</Btn>{' '}
                <Btn alt onClick={() => act(() => api('/exchange/listings', 'POST', { booking_id: b.id }), 'Listed in the exchange marketplace')}>List for exchange</Btn>
              </>}
              {b.team_request_id && <Mute>team booking</Mute>}
            </>)}</Td>
          </tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Offers */
export function OffersPage({ me, reloadMe }) {
  const act = useAction()
  const st = useData(() => api('/offers'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Waitlist offers">
        <Row>
          <label className="text-sm"><input type="checkbox" checked={!!me.auto_accept} onChange={(e) => act(async () => { await api('/me/auto-accept', 'PUT', { enabled: e.target.checked }); await reloadMe() }, 'Preference saved')} /> Automatically accept offers for slots I'm waiting for</label>
        </Row>
        <Table head={['Slot', 'Status', 'Expires', '']} rows={rows.map((o) => (
          <tr key={o.id}>
            <Td>{o.slot.lab} · {fmt(o.slot.start)}</Td><Td><Tag>{o.status}</Tag></Td><Td>{fmt(o.expires_at)}</Td>
            <Td>{o.status === 'pending' && (<>
              <Btn onClick={() => act(() => api(`/offers/${o.id}/accept`, 'POST'), 'Offer accepted: booking confirmed')}>Accept</Btn>{' '}
              <Btn alt onClick={() => act(() => api(`/offers/${o.id}/decline`, 'POST'), 'Offer declined')}>Decline</Btn></>)}</Td>
          </tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Teams */
function TeamCard({ t, meId }) {
  const act = useAction()
  const [email, setEmail] = useState('')
  const [slots, setSlots] = useState('')
  const [consec, setConsec] = useState(1)
  const leader = t.leader_id === meId
  return (
    <div className="border border-line rounded-sm p-3 mt-2.5">
      <b>{t.name}</b> <Mute className="font-mono text-xs">#{t.id} · {t.members.length} members · {t.my_status}{leader ? ' · leader' : ''}</Mute>
      {t.my_status === 'invited' && (
        <Row>
          <Btn onClick={() => act(() => api(`/teams/${t.id}/accept`, 'POST'), 'Joined team')}>Accept invite</Btn>
          <Btn alt onClick={() => act(() => api(`/teams/${t.id}/decline`, 'POST'), 'Invite declined')}>Decline</Btn>
        </Row>
      )}
      {leader && (<>
        <Row>
          <Input placeholder="member email" value={email} onChange={(e) => setEmail(e.target.value)} />
          <Btn alt onClick={() => act(() => api(`/teams/${t.id}/invite`, 'POST', { email }), 'Invitation sent')}>Invite</Btn>
        </Row>
        <Row>
          <Input placeholder="start slot ids, best first (1,2)" value={slots} onChange={(e) => setSlots(e.target.value)} />
          <label className="text-sm">consecutive <Input type="number" min="1" max="6" className="w-16" value={consec} onChange={(e) => setConsec(+e.target.value)} /></label>
          <Btn onClick={() => act(() => api(`/teams/${t.id}/requests`, 'POST', { start_slot_ids: slots.split(',').map(Number).filter(Boolean), consecutive_slots: consec }, { 'Idempotency-Key': uuid() }), 'Team request submitted')}>Request block</Btn>
        </Row>
        {t.members.filter((m) => m !== meId).map((m) => (
          <Row key={m}><Mute className="font-mono text-xs">member {m}</Mute>
            <Btn alt onClick={() => act(() => api(`/teams/${t.id}/remove`, 'POST', { student_id: m }), 'Member removed')}>Remove</Btn></Row>
        ))}
      </>)}
    </div>
  )
}

export function TeamsPage({ me }) {
  const act = useAction()
  const [name, setName] = useState('')
  const st = useData(async () => ({ teams: await api('/teams/mine'), reqs: await api('/teams/requests/mine') }))
  return (
    <Loading state={st}>{({ teams, reqs }) => (
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="TeamSync: teams">
          <Row><Input placeholder="new team name" value={name} onChange={(e) => setName(e.target.value)} />
            <Btn onClick={() => act(async () => { await api('/teams', 'POST', { name }); setName('') }, 'Team created')}>Create</Btn></Row>
          {teams.map((t) => <TeamCard key={t.id} t={t} meId={me.id} />)}
        </Card>
        <Card title="Team booking requests">
          <Mute className="block text-sm mb-2">Group bookings are all-or-nothing: every member gets a seat in every slot of the block, or the request waits.</Mute>
          <Table head={['#', 'Team', 'Status', 'Block', '']} rows={reqs.map((r) => (
            <tr key={r.id}>
              <Td>{r.id}</Td><Td>{r.team_id}</Td><Td><Tag>{r.status}</Tag></Td><Td mono>{r.start_slot_ids.join(',')} × {r.consecutive_slots}</Td>
              <Td>
                {r.status === 'allocated' && <Btn alt onClick={() => act(() => api(`/teams/requests/${r.id}/cancel`, 'POST'), 'Team booking cancelled')}>Cancel booking</Btn>}
                {r.status === 'waiting' && <Btn alt onClick={() => act(() => api(`/teams/requests/${r.id}/withdraw`, 'POST'), 'Request withdrawn')}>Withdraw</Btn>}
              </Td>
            </tr>
          ))} />
        </Card>
      </div>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Timetable */
export function TimetablePage() {
  const act = useAction()
  const [f, setF] = useState({ start: '', end: '', title: '' })
  const [csv, setCsv] = useState('')
  const st = useData(() => api('/timetable'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Unavailable periods (lectures, exams…)">
        <Row>
          <Input type="datetime-local" aria-label="start" value={f.start} onChange={(e) => setF({ ...f, start: e.target.value })} />
          <Input type="datetime-local" aria-label="end" value={f.end} onChange={(e) => setF({ ...f, end: e.target.value })} />
          <Input placeholder="title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} />
          <Btn onClick={() => act(() => api('/timetable', 'POST', { start: toUtcIso(f.start), end: toUtcIso(f.end), title: f.title }), 'Period added')}>Add</Btn>
        </Row>
        <textarea className="field w-full" rows={3} placeholder={'CSV upload:\ntitle,start,end\nMath,2026-12-01T10:00,2026-12-01T11:00'} value={csv} onChange={(e) => setCsv(e.target.value)} />
        <Btn alt onClick={() => act(() => api('/timetable/csv', 'POST', { csv }), (r) => `Imported ${r.imported} rows`)}>Import CSV</Btn>
        <Table head={['Title', 'Start', 'End', '']} rows={rows.map((r) => (
          <tr key={r.id}><Td>{r.title}</Td><Td>{fmt(r.start_time)}</Td><Td>{fmt(r.end_time)}</Td>
            <Td><Btn alt onClick={() => act(() => api(`/timetable/${r.id}`, 'DELETE'), 'Removed')}>Delete</Btn></Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ FlexiSlot */
export function ExchangePage() {
  const act = useAction()
  const { toast } = useApp()
  const st = useData(async () => {
    const [listings, cycles, history, pending, bookings] = await Promise.all([
      api('/exchange/listings'), api('/exchange/cycles'), api('/exchange/history'), api('/exchange/pending'), api('/bookings/mine'),
    ])
    return { listings, cycles: cycles.cycles, history, pending, mine: bookings.filter((b) => b.status === 'confirmed' && !b.team_request_id) }
  })
  const [mineSel, setMineSel] = useState({})
  const report = (r) => toast(`Exchange ${r.id}: ${r.status}${r.failure_reason ? ' — ' + r.failure_reason : ''}`, r.status === 'failed')
  return (
    <Loading state={st}>{({ listings, cycles, history, pending, mine }) => (
      <div className="grid gap-4 md:grid-cols-2">
        <Card title="FlexiSlot marketplace">
          <Table head={['Booking', 'Slot', 'Swap with']} rows={listings.map((l) => (
            <tr key={l.listing_id}>
              <Td>{l.booking_id}</Td><Td>{l.slot.lab} · {fmt(l.slot.start)}</Td>
              <Td>
                <select className="field" aria-label={`my booking for ${l.booking_id}`} value={mineSel[l.booking_id] || ''} onChange={(e) => setMineSel({ ...mineSel, [l.booking_id]: e.target.value })}>
                  <option value="">my booking…</option>
                  {mine.map((m) => <option key={m.id} value={m.id}>#{m.id} {fmt(m.slot.start)}</option>)}
                </select>{' '}
                <Btn disabled={!mineSel[l.booking_id]} onClick={() => act(() => api('/exchange/request', 'POST', { my_booking_id: +mineSel[l.booking_id], target_booking_id: l.booking_id }), 'Exchange requested; waiting for the other student')}>Request</Btn>
              </Td>
            </tr>
          ))} empty="No listings from other students." />
          <h3 className="font-serif font-bold mt-4 mb-1">Proposals awaiting consent</h3>
          {pending.length ? pending.map((e) => (
            <div key={e.id} className="border border-line rounded-sm p-2 my-1.5 text-sm">
              <b>Exchange #{e.id}</b> <Tag>{e.kind}</Tag> bookings {e.booking_ids.join(' → ')}
              <div className="font-mono text-xs text-mute">{e.slots.map((s) => `${s.lab} ${fmt(s.start)}`).join('  ⇒  ')}</div>
              {e.i_consented ? <Mute>You consented; waiting for others.</Mute> : (
                <Row>
                  <Btn onClick={() => act(async () => { const r = await api(`/exchange/${e.id}/consent`, 'POST'); report(r); return r })}>Consent</Btn>
                  <Btn alt onClick={() => act(() => api(`/exchange/${e.id}/reject`, 'POST'), 'Exchange rejected')}>Reject</Btn>
                </Row>
              )}
            </div>
          )) : <Mute className="text-sm">None.</Mute>}
        </Card>
        <Card title="Circular exchanges & history">
          {cycles.length ? cycles.map((c) => (
            <Row key={c.join()}>
              <span className="font-mono">{c.join(' → ')} → {c[0]}</span>
              <Btn alt onClick={() => act(() => api('/exchange/cycles/propose', 'POST', { booking_ids: c }), 'Cycle proposed; every participant must consent')}>Propose</Btn>
            </Row>
          )) : <Mute className="text-sm">No circular exchange involving you was detected. List a booking and say which slots you would accept.</Mute>}
          <h3 className="font-serif font-bold mt-4 mb-1">History</h3>
          <Table head={['Exchange', 'Booking', 'Old → New slot']} rows={history.map((h) => (
            <tr key={h.exchange_id + '-' + h.booking_id}><Td>{h.exchange_id}</Td><Td>{h.booking_id}</Td><Td mono>{h.old_slot_id} → {h.new_slot_id}</Td></tr>
          ))} />
        </Card>
      </div>
    )}</Loading>
  )
}

/* ------------------------------------------------------------------ Notifications */
export function NotificationsPage() {
  const st = useData(() => api('/notifications'))
  return (
    <Loading state={st}>{(rows) => (
      <Card title="Notifications (live)">
        <Table head={['When', 'Type', 'Message']} rows={rows.slice().reverse().map((n) => (
          <tr key={n.id}><Td mono>{fmt(n.created_at)}</Td><Td>{n.type}</Td><Td>{n.message}</Td></tr>
        ))} />
      </Card>
    )}</Loading>
  )
}
