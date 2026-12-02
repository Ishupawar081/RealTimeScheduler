/** True end-to-end: the React app talks to a REAL backend. Run with E2E_BASE=http://127.0.0.1:8300 */
import { render, screen, cleanup, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import App from '../App'
import { setToken } from '../api'

const BASE = process.env.E2E_BASE
const realFetch = globalThis.fetch
const j = async (path, method, body, token) => {
  const r = await realFetch(BASE + '/api' + path, { method, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body && JSON.stringify(body) })
  return r.json()
}
afterEach(() => cleanup())

describe.skipIf(!BASE)('React UI against the real API', () => {
  it('student registers, requests a slot, gets allocated and sees it in Bookings', async () => {
    const admin = (await j('/auth/login', 'POST', { email: 'admin@example.edu', password: 'admin12345' })).token
    const lab = await j('/admin/labs', 'POST', { name: 'E2E Lab' }, admin)
    const start = new Date(Date.now() + 3 * 864e5); start.setMinutes(0, 0, 0)
    const iso = (d) => d.toISOString().slice(0, 19)
    const slot = await j('/admin/slots', 'POST', { lab_id: lab.id, start: iso(start), end: iso(new Date(+start + 36e5)), capacity: 1 }, admin)
    const round = await j('/admin/rounds', 'POST', { deadline: iso(new Date(Date.now() + 864e5)) }, admin)

    globalThis.fetch = (url, opts) => realFetch(String(url).startsWith('/') ? BASE + url : url, opts)
    setToken(null)
    render(<App />)
    const user = userEvent.setup()
    const email = `e2e${Date.now()}@x.edu`
    await user.type(await screen.findByLabelText('email'), email)
    await user.type(screen.getByLabelText('password'), 'password123')
    await user.type(screen.getByLabelText('name'), 'E2E Student')
    await user.click(screen.getByText('Register'))

    await screen.findByText(/queue position|Current round/)
    await waitFor(() => expect(screen.getAllByText('E2E Lab').length).toBeGreaterThan(0), { timeout: 5000 })
    await user.click(screen.getAllByRole('button', { name: 'Pick' })[0])
    await user.click(screen.getByText('Submit request'))
    expect(await screen.findByText('Request submitted')).toBeTruthy()

    const run = await j(`/admin/rounds/${round.id}/run`, 'POST', undefined, admin)
    expect(run.allocated).toBe(1)

    await user.click(screen.getByText('Bookings'))
    expect(await screen.findByText('confirmed', {}, { timeout: 5000 })).toBeTruthy()
    await user.click(screen.getByText('My requests'))
    await user.click(await screen.findByText('Why?'))
    expect(await screen.findByText(/Allocated through|Prioritised/)).toBeTruthy()
    globalThis.fetch = realFetch
  })
})
