import { render, screen, waitFor, cleanup } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { setToken } from '../api'

const soon = (h) => new Date(Date.now() + h * 3600e3).toISOString().slice(0, 19)
const calls = []
function fakeApi(routes) {
  globalThis.fetch = vi.fn(async (url, opts = {}) => {
    const key = `${opts.method || 'GET'} ${String(url).replace('/api', '').split('?')[0]}`
    calls.push({ key, body: opts.body ? JSON.parse(opts.body) : undefined })
    const h = routes[key]
    if (!h) return { ok: false, status: 404, statusText: 'nf', json: async () => ({ detail: 'no route ' + key }) }
    return { ok: true, status: 200, json: async () => (typeof h === 'function' ? h(opts) : h) }
  })
}
beforeEach(() => { calls.length = 0; setToken(null) })
afterEach(() => cleanup())

const student = {
  'POST /auth/login': { token: 't' }, 'POST /auth/register': { token: 't', id: 1 },
  'GET /auth/me': { id: 1, email: 's@x.edu', name: 'S', role: 'student', auto_accept: false },
  'GET /labs': [{ id: 1, name: 'Robotics', equipment: '', seat_count: 4, location: 'B' }],
  'GET /slots': [{ id: 11, lab_id: 1, lab: 'Robotics', start: soon(30), end: soon(31), capacity: 4, remaining: 3 }],
  'GET /rounds/current': null, 'GET /fairness/me': { missed_previous: false, consecutive_failures: 0, total_failures: 0, total_allocations: 0 },
  'GET /waitlist/position': { position: null }, 'GET /notifications/unread': { unread: 0 }, 'GET /exceptions/mine': [],
  'GET /slots/11/seats': { slot: { start: soon(30) }, remaining: 3, bookable: 3, queue_reserved: 0, rows: 2, cols: 2, seats: [
    { id: 1, label: 'A1', row: 0, col: 0, state: 'taken' }, { id: 2, label: 'A2', row: 0, col: 1, state: 'free' },
    { id: 3, label: 'B1', row: 1, col: 0, state: 'free' }, { id: 4, label: 'B2', row: 1, col: 1, state: 'disabled' }] },
  'POST /bookings/seat': { id: 9, seat: 'A2' },
}

describe('auth', () => {
  it('Register creates an account and Log in only logs in (no accidental submit)', async () => {
    fakeApi(student)
    render(<App />)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('email'), 'new@x.edu')
    await user.type(screen.getByLabelText('password'), 'password123')
    await user.type(screen.getByLabelText('name'), 'New Student')
    await user.click(screen.getByRole('button', { name: 'Register' }))
    await screen.findByRole('heading', { name: 'Fair queue' })
    const reg = calls.filter((c) => c.key === 'POST /auth/register')
    expect(reg).toHaveLength(1)
    expect(reg[0].body).toMatchObject({ email: 'new@x.edu', name: 'New Student' })
    expect(calls.some((c) => c.key === 'POST /auth/login')).toBe(false)
  })
})

describe('seat booking', () => {
  it('books the clicked seat and never offers taken/disabled seats', async () => {
    fakeApi(student)
    setToken('t')
    render(<App />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Book a seat/ }))
    await user.click(await screen.findByText(/3\/4 free/))
    expect((await screen.findByRole('button', { name: 'seat A1 taken' })).disabled).toBe(true)
    expect(screen.getByRole('button', { name: 'seat B2 disabled' }).disabled).toBe(true)
    await user.click(screen.getByRole('button', { name: 'seat A2 free' }))
    await user.click(screen.getByRole('button', { name: 'Book seat A2' }))
    await waitFor(() => expect(calls.find((c) => c.key === 'POST /bookings/seat')).toBeTruthy())
    expect(calls.find((c) => c.key === 'POST /bookings/seat').body).toEqual({ slot_id: 11, seat_id: 2 })
    expect(await screen.findByText(/Booked seat A2/)).toBeTruthy()
  })
})

describe('admin', () => {
  const admin = {
    'GET /auth/me': { id: 9, email: 'a@x.edu', name: 'A', role: 'admin' },
    'GET /admin/stats': { students: 1, database: 'up', redis: 'up', current_round: null },
    'GET /admin/alerts': [], 'GET /admin/scheduler': { enabled: true, paused: false, interval_minutes: 5, mode: 'automatic' },
    'GET /admin/waitlist': { round: null, queue: [], offers: [] },
    'GET /admin/exceptions': [{ id: 4, student: 'Asha', slot: { lab: 'Robotics', start: soon(5) }, reason: 'thesis demo', status: 'pending' }],
    'GET /admin/bookings': [],
    'POST /admin/exceptions/4/decide': { id: 4, status: 'approved' },
    'GET /admin/scheduler/runs': [{ id: 3, trigger: 'auto', status: 'success', started_at: soon(-1), duration_ms: 12, pending_requests: 2, allocated: 1, rejected: 1, team_allocated: 0, team_rejected: 0, failures: 0, details: {} }],
    'PUT /admin/scheduler': { enabled: true, paused: true, interval_minutes: 5, mode: 'paused' },
  }
  it('switches queue tabs without crashing (regression: stale data of another tab) and approves exceptions', async () => {
    fakeApi(admin)
    setToken('t')
    render(<App />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Queues & bookings/ }))
    await screen.findByText('Nobody is waiting.')
    await user.click(screen.getByRole('tab', { name: 'Exceptions' }))
    await user.click(await screen.findByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(calls.find((c) => c.key === 'POST /admin/exceptions/4/decide').body).toEqual({ approve: true, note: '' }))
    await user.click(screen.getByRole('tab', { name: 'Bookings' }))
    expect(await screen.findByText('Nothing here yet.')).toBeTruthy()
  })
  it('scheduler page shows the run log and pauses', async () => {
    fakeApi(admin)
    setToken('t')
    render(<App />)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /Auto allocation/ }))
    expect(await screen.findByText('every 5 minutes')).toBeTruthy()
    expect(screen.getAllByText('12 ms').length).toBe(2)          // KPI tile + log row
    await user.click(screen.getByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(calls.find((c) => c.key === 'PUT /admin/scheduler').body).toEqual({ paused: true }))
  })
})
