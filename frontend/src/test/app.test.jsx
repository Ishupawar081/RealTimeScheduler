import { render, screen, waitFor, cleanup } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { setToken } from '../api'

const soon = (h) => new Date(Date.now() + h * 3600e3).toISOString().slice(0, 19)
const calls = []

/** Minimal fake API keyed by "METHOD /path". */
function fakeApi(routes) {
  globalThis.fetch = vi.fn(async (url, opts = {}) => {
    const key = `${opts.method || 'GET'} ${String(url).replace('/api', '').split('?')[0]}`
    calls.push({ key, body: opts.body ? JSON.parse(opts.body) : undefined, headers: opts.headers })
    const handler = routes[key]
    if (!handler) return { ok: false, status: 404, statusText: 'nf', json: async () => ({ detail: 'no route ' + key }) }
    const out = typeof handler === 'function' ? handler(opts) : handler
    return { ok: true, status: 200, json: async () => out }
  })
}

const studentRoutes = {
  'POST /auth/login': { token: 't-student' },
  'GET /auth/me': { id: 1, email: 's@x.edu', name: 'S', role: 'student', auto_accept: false },
  'GET /labs': [{ id: 1, name: 'GPU Lab', equipment: 'gpu' }],
  'GET /slots': [
    { id: 11, lab_id: 1, lab: 'GPU Lab', start: soon(30), end: soon(31), capacity: 2, remaining: 2 },
    { id: 12, lab_id: 1, lab: 'GPU Lab', start: soon(40), end: soon(41), capacity: 2, remaining: 1 },
  ],
  'GET /rounds/current': { id: 1, number: 1, deadline: soon(5), status: 'open' },
  'GET /fairness/me': { missed_previous: true, consecutive_failures: 2, total_failures: 2, total_allocations: 0 },
  'GET /waitlist/position': { position: 3, of: 9 },
  'POST /requests': { id: 5, status: 'waiting', round_id: 1, created: true },
}

beforeEach(() => { calls.length = 0; setToken(null) })
afterEach(() => cleanup())

async function login(email = 's@x.edu') {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('email'), email)
  await user.type(screen.getByLabelText('password'), 'password123')
  await user.click(screen.getByText('Log in'))
  return user
}

describe('student UI', () => {
  it('shows the login form, then slots with the fairness record after login', async () => {
    fakeApi(studentRoutes)
    render(<App />)
    await login()
    expect(await screen.findByText(/GPU Lab \(gpu\)/)).toBeTruthy()
    expect(screen.getByText(/queue position/)).toBeTruthy()
    expect(screen.getAllByText('GPU Lab').length).toBeGreaterThan(1)
  })

  it('submits ranked preferences in click order with an idempotency key', async () => {
    fakeApi(studentRoutes)
    render(<App />)
    const user = await login()
    await screen.findByText(/queue position/)
    const pickBtns = () => screen.getAllByRole('button', { name: 'Pick' })
    await user.click(pickBtns()[1])   // slot 12 first
    await user.click(pickBtns()[0])   // then slot 11
    expect(screen.getByTestId('picked').textContent).toBe('12 → 11')
    await user.click(screen.getByText('Submit request'))
    await waitFor(() => expect(screen.getByText('Request submitted')).toBeTruthy())
    const post = calls.find((c) => c.key === 'POST /requests')
    expect(post.body.preferences).toEqual([12, 11])
    expect(post.headers['Idempotency-Key']).toBeTruthy()
  })

  it('surfaces API errors as toasts', async () => {
    fakeApi(studentRoutes)
    globalThis.fetch.mockImplementation(async (url, opts = {}) => {
      if ((opts.method || 'GET') === 'POST' && String(url).endsWith('/requests')) {
        return { ok: false, status: 409, statusText: 'c', json: async () => ({ detail: 'no open allocation round' }) }
      }
      const key = `${opts.method || 'GET'} ${String(url).replace('/api', '').split('?')[0]}`
      return { ok: true, status: 200, json: async () => studentRoutes[key] }
    })
    render(<App />)
    const user = await login()
    await screen.findByText(/queue position/)
    await user.click(screen.getAllByRole('button', { name: 'Pick' })[0])
    await user.click(screen.getByText('Submit request'))
    expect(await screen.findByText('no open allocation round')).toBeTruthy()
  })

  it('offers consent/reject for pending exchange proposals', async () => {
    fakeApi({
      ...studentRoutes,
      'GET /exchange/listings': [], 'GET /exchange/cycles': { cycles: [] }, 'GET /exchange/history': [], 'GET /bookings/mine': [],
      'GET /exchange/pending': [{ id: 7, kind: 'direct', booking_ids: [1, 2], status: 'pending', consents: [2], failure_reason: null, i_consented: false,
        slots: [{ lab: 'GPU Lab', start: soon(30) }, { lab: 'GPU Lab', start: soon(40) }] }],
      'POST /exchange/7/consent': { id: 7, status: 'executed', failure_reason: null },
    })
    render(<App />)
    const user = await login()
    await user.click(await screen.findByText('Exchange'))
    await user.click(await screen.findByText('Consent'))
    await waitFor(() => expect(calls.some((c) => c.key === 'POST /exchange/7/consent')).toBe(true))
    expect(await screen.findByText(/Exchange 7: executed/)).toBeTruthy()
  })
})

describe('admin UI', () => {
  const adminRoutes = {
    'POST /auth/login': { token: 't-admin' },
    'GET /auth/me': { id: 9, email: 'a@x.edu', name: 'A', role: 'admin', auto_accept: false },
    'GET /admin/stats': { students: 12, labs: 2, open_slots: 5, waiting_requests: 7, confirmed_bookings: 3, cancelled_bookings: 1, waiting_team_requests: 0,
      pending_offers: 0, pending_exchanges: 0, pending_events: 0, pending_notifications: 0, current_round: { id: 1, number: 4, deadline: soon(2) }, redis: 'disabled', database: 'up' },
    'POST /admin/simulations': { id: 3, params: {}, results: ['fcfs', 'combined'].map((p, i) => ({ policy: p, allocation_success_rate: 0.3, first_time_success_rate: 0.3 + i / 5,
      preference_satisfaction: 0.9, lab_utilization: 1, jain_index: 0.7 + i / 4, avg_waiting_rounds: 1.2, avg_unsuccessful_rounds: 5, allocation_distribution: { 0: 3, 1: 4 } })) },
  }
  it('shows system monitoring stats', async () => {
    fakeApi(adminRoutes)
    render(<App />)
    await login('a@x.edu')
    expect((await screen.findByTestId('stat-students')).textContent).toBe('12')
    expect(screen.getByText('redis: disabled')).toBeTruthy()
  })
  it('runs the simulator and draws the comparison chart', async () => {
    fakeApi(adminRoutes)
    render(<App />)
    const user = await login('a@x.edu')
    await user.click(await screen.findByText('Simulator'))
    await user.click(await screen.findByText('Run all policies'))
    expect(await screen.findByRole('img', { name: /policy comparison chart/ })).toBeTruthy()
    expect(screen.getByText("Jain's fairness index")).toBeTruthy()
  })
})
