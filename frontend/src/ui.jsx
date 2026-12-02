import { createContext, useCallback, useContext, useEffect, useState } from 'react'

const Ctx = createContext({ toast: () => {}, refreshKey: 0, bump: () => {} })
export const useApp = () => useContext(Ctx)

export function AppProvider({ children }) {
  const [toasts, setToasts] = useState([])
  const [refreshKey, setKey] = useState(0)
  const toast = useCallback((message, bad = false) => {
    const id = Math.random()
    setToasts((t) => [...t, { id, message, bad }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5000)
  }, [])
  const bump = useCallback(() => setKey((k) => k + 1), [])
  return (
    <Ctx.Provider value={{ toast, refreshKey, bump }}>
      {children}
      <div className="fixed right-4 bottom-4 grid gap-1.5 max-w-sm z-50" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} role="status" className={`px-3 py-2 rounded-sm text-[13px] text-bg ${t.bad ? 'bg-bad' : 'bg-ink'}`}>
            {t.message}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  )
}

/** Loads data, reloads whenever a live event (SSE) or manual action bumps the key. */
export function useData(loader, deps = []) {
  const { refreshKey } = useApp()
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const depsKey = JSON.stringify(deps)
  const [lastKey, setLastKey] = useState(depsKey)
  // Different inputs (another tab, lab, slot...) = different data shape: never render the old data with the new view.
  if (lastKey !== depsKey) {
    setLastKey(depsKey)
    setState({ data: null, error: null, loading: true })
  }
  useEffect(() => {
    let alive = true
    loader()
      .then((data) => alive && setState({ data, error: null, loading: false }))
      .catch((error) => alive && setState({ data: null, error, loading: false }))
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey, ...deps])
  return state
}

/** Wraps an async action: toast on success/failure, then refresh data. */
export function useAction() {
  const { toast, bump } = useApp()
  return useCallback(async (fn, okMessage) => {
    try {
      const r = await fn()
      if (okMessage) toast(typeof okMessage === 'function' ? okMessage(r) : okMessage)
      bump()
      return r
    } catch (e) {
      toast(e.message, true)
    }
  }, [toast, bump])
}

export const Card = ({ title, children, className = '' }) => (
  <section className={`bg-card border border-line rounded-sm p-4 ${className}`}>
    {title && <h2 className="font-serif font-bold text-[17px] mb-2.5">{title}</h2>}
    {children}
  </section>
)

export const Btn = ({ alt, className = '', ...p }) => (
  <button className={`btn ${alt ? 'btn-alt' : ''} ${className}`} {...p} />
)
export const Input = ({ className = '', ...p }) => <input className={`field ${className}`} {...p} />
export const Row = ({ children, className = '' }) => <div className={`flex gap-2 flex-wrap items-center my-1.5 ${className}`}>{children}</div>
export const Tag = ({ children }) => <span className="font-mono text-[11px] font-semibold px-1.5 py-0.5 border border-line rounded-sm">{children}</span>
export const Mute = ({ children, className = '' }) => <span className={`text-mute ${className}`}>{children}</span>

export function Table({ head, rows, empty = 'Nothing here yet.' }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse">
        <thead><tr>{head.map((h) => <th key={h} className="th">{h}</th>)}</tr></thead>
        <tbody>
          {rows.length ? rows : <tr><td colSpan={head.length} className="td text-mute">{empty}</td></tr>}
        </tbody>
      </table>
    </div>
  )
}
export const Td = ({ children, mono, className = '' }) => <td className={`td ${mono ? 'font-mono' : ''} ${className}`}>{children}</td>

export function Loading({ state, children }) {
  if (state.loading && !state.data) return <p className="text-mute">Loading…</p>
  if (state.error) return <Card><p className="text-bad">{state.error.message}</p></Card>
  return children(state.data)
}

/** Horizontal grouped bars (SVG) used by the fairness simulator. */
export function BarChart({ groups, series, width = 620 }) {
  const colors = ['#c2410c', '#2f6b3a', '#1d4e89', '#7a5c00', '#6b2f6b']
  let y = 8
  const els = []
  groups.forEach((g) => {
    els.push(<text key={g.label} x="0" y={y + 12} fontSize="12" fontWeight="700" fill="currentColor">{g.label}</text>)
    y += 18
    series.forEach((s, i) => {
      const v = g.values[s] ?? 0
      els.push(
        <g key={g.label + s}>
          <text x="0" y={y + 11} fontSize="11" fontFamily="monospace" fill="currentColor">{s}</text>
          <rect x="130" y={y} width={Math.max(1, v * 380)} height="13" fill={colors[i % colors.length]} />
          <text x={136 + v * 380} y={y + 11} fontSize="11" fontFamily="monospace" fill="currentColor">{v.toFixed(3)}</text>
        </g>,
      )
      y += 17
    })
    y += 10
  })
  return <svg role="img" aria-label="policy comparison chart" viewBox={`0 0 ${width} ${y}`} width="100%" style={{ maxWidth: width }} className="text-ink">{els}</svg>
}

/* ------------------------------------------------------------------ extended kit */
const TONES = {
  ok: 'badge-ok', good: 'badge-ok', warn: 'badge-warn', bad: 'badge-bad', info: 'badge-info', mute: 'badge-mute',
}
const STATUS_TONE = {
  confirmed: 'ok', allocated: 'ok', executed: 'ok', succeeded: 'ok', approved: 'ok', success: 'ok', online: 'ok', active: 'ok', present: 'ok', accepted: 'ok',
  waiting: 'info', pending: 'info', queued: 'info', running: 'info', open: 'info', requested: 'info', processing: 'info', automatic: 'ok',
  empty: 'mute', skipped: 'mute', withdrawn: 'mute', cancelled: 'mute', expired: 'mute', closed: 'mute', completed: 'mute', disabled: 'mute', declined: 'mute', none: 'mute', maintenance: 'warn', paused: 'warn',
  unsuccessful: 'warn', at_risk: 'warn', timeout: 'warn', warning: 'warn', offline: 'warn', 'deadline-only': 'warn',
  failed: 'bad', rejected: 'bad', critical: 'bad', no_show: 'bad',
}
export const Badge = ({ tone = 'mute', children, title }) => <span title={title} className={`badge ${TONES[tone] || 'badge-mute'}`}>{children}</span>
export const Status = ({ s }) => <Badge tone={STATUS_TONE[s] || 'mute'}>{String(s ?? '—').replace(/_/g, ' ')}</Badge>

export function Tabs({ tabs, value, onChange }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map(([k, label, count]) => (
        <button key={k} role="tab" aria-selected={value === k} className={`tab ${value === k ? 'tab-on' : ''}`} onClick={() => onChange(k)}>
          {label}{count ? <span className="tab-count">{count}</span> : null}
        </button>
      ))}
    </div>
  )
}

export const Stat = ({ label, value, testid, hint, tone }) => (
  <div className={`stat ${tone ? 'stat-' + tone : ''}`}>
    <div className="stat-value" data-testid={testid}>{value}</div>
    <div className="stat-label">{label}</div>
    {hint && <div className="stat-hint">{hint}</div>}
  </div>
)

export const Progress = ({ value, label }) => (
  <div className="progress" role="progressbar" aria-valuenow={Math.round((value || 0) * 100)} aria-label={label || 'progress'}>
    <div className="progress-bar" style={{ width: `${Math.min(100, Math.round((value || 0) * 100))}%` }} />
  </div>
)

export const Field = ({ label, children, hint, className = '' }) => (
  <label className={`fld ${className}`}><span className="fld-label">{label}</span>{children}{hint && <span className="fld-hint">{hint}</span>}</label>
)

export const Select = ({ className = '', children, ...p }) => <select className={`field ${className}`} {...p}>{children}</select>

export const Empty = ({ children }) => <div className="empty">{children}</div>

export const Note = ({ children, tone = 'info' }) => <div className={`note note-${tone}`}>{children}</div>

/** Physical seat layout. seats: [{id,label,row,col,state}], state in free|taken|mine|disabled. */
export function SeatMap({ seats, rows, cols, selected = [], onToggle, highlight = [], readOnly, adminMode }) {
  if (!seats || !seats.length) return <Empty>This lab has no physical seat layout yet.</Empty>
  const sel = new Set(selected), hi = new Set(highlight)
  return (
    <div className="seatmap-wrap">
      <div className="seatmap-front">FRONT / INSTRUCTOR</div>
      <div className="seatmap" style={{ gridTemplateColumns: `repeat(${cols}, minmax(34px, 46px))`, gridTemplateRows: `repeat(${rows}, 40px)` }}>
        {seats.map((s) => {
          const st = sel.has(s.id) ? 'selected' : hi.has(s.id) ? 'suggested' : s.state
          const clickable = !readOnly && (adminMode || s.state === 'free')
          return (
            <button key={s.id} type="button" data-seat={s.label} aria-label={`seat ${s.label} ${s.state}`} aria-pressed={sel.has(s.id)}
              className={`seat seat-${st}`} style={{ gridRow: s.row + 1, gridColumn: s.col + 1 }} disabled={!clickable}
              title={`${s.label} · ${s.state}${s.has_gpu ? ' · GPU' : ''}`} onClick={() => clickable && onToggle && onToggle(s)}>
              {s.label}{s.has_gpu && <i className="seat-gpu" />}
            </button>
          )
        })}
      </div>
      <div className="seat-legend">
        {[['free', 'Free'], ['selected', 'Selected'], ['suggested', 'Suggested'], ['mine', 'Yours'], ['taken', 'Taken'], ['disabled', 'Unavailable']].map(([k, l]) => (
          <span key={k}><i className={`seat-dot seat-${k}`} />{l}</span>
        ))}
      </div>
    </div>
  )
}

/** Re-runs the loader every `ms` while mounted (used for live job progress / scheduler status). */
export function usePoll(ms) {
  const { bump } = useApp()
  useEffect(() => { const t = setInterval(bump, ms); return () => clearInterval(t) }, [ms, bump])
}
