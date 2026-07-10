'use client'

import { useState } from 'react'
import type { PortfolioDiagnostic } from '@/lib/portfolio'

type State =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'done'; data: PortfolioDiagnostic }

const SAMPLE_CSV = `ticker,shares,cost_basis_per_share
AAPL,50,148.20
NVDA,20,820.00
SPY,100,432.50`

export function PortfolioXRay() {
  const [csv, setCsv] = useState('')
  const [state, setState] = useState<State>({ status: 'idle' })

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!csv.trim()) return
    setState({ status: 'loading' })
    try {
      const res = await fetch('/api/portfolio/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ csv }),
      })
      const json = await res.json()
      if (!res.ok) throw new Error(json.error ?? `Error ${res.status}`)
      setState({ status: 'done', data: json.diagnostic })
    } catch (err) {
      setState({ status: 'error', message: err instanceof Error ? err.message : String(err) })
    }
  }

  function handleReset() {
    setState({ status: 'idle' })
    setCsv('')
  }

  if (state.status === 'done') {
    return <DiagnosticView data={state.data} onReset={handleReset} />
  }

  return (
    <form onSubmit={handleSubmit} className="stack" style={{ maxWidth: 720 }}>
      <div className="panel stack">
        <div>
          <h2 style={{ margin: '0 0 6px' }}>Paste your holdings CSV</h2>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            Export from your broker or format manually. Needs: <code>ticker</code>, <code>shares</code>, and optionally <code>cost_basis_per_share</code>.
          </p>
        </div>
        <textarea
          value={csv}
          onChange={(e) => setCsv(e.target.value)}
          placeholder={SAMPLE_CSV}
          spellCheck={false}
        />
        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <button
            type="submit"
            className="button primary"
            disabled={state.status === 'loading' || !csv.trim()}
          >
            {state.status === 'loading' ? 'Analyzing…' : 'Run X-Ray'}
          </button>
          {csv && (
            <button type="button" className="button" onClick={() => setCsv('')}>
              Clear
            </button>
          )}
        </div>
        {state.status === 'error' && (
          <p style={{ color: 'var(--bad)', margin: 0, fontSize: 13 }}>{state.message}</p>
        )}
      </div>

      <div className="panel" style={{ fontSize: 12, color: 'var(--muted)' }}>
        <strong style={{ display: 'block', marginBottom: 6 }}>Expected CSV format</strong>
        <pre style={{ margin: 0, fontFamily: 'monospace', lineHeight: 1.7 }}>{SAMPLE_CSV}</pre>
      </div>
    </form>
  )
}

function DiagnosticView({
  data,
  onReset,
}: {
  data: PortfolioDiagnostic
  onReset: () => void
}) {
  const flaggedCount = data.holdings.filter((h) => h.flags.length > 0).length
  const scoredCount = data.holdings.filter((h) => h.score).length
  const etfHoldings = data.holdings.filter((h) => h.ticker in { SPY: 1, QQQ: 1, VTI: 1 })

  return (
    <div className="stack">
      {/* Summary metrics */}
      <section className="grid metrics">
        <div className="metric">
          <span className="muted">Cost Basis</span>
          <strong>${data.totalCostBasis.toLocaleString(undefined, { maximumFractionDigits: 0 })}</strong>
        </div>
        <div className="metric">
          <span className="muted">Holdings</span>
          <strong>{data.holdings.length}</strong>
        </div>
        <div className="metric">
          <span className="muted">War Room Scored</span>
          <strong>{scoredCount}/{data.holdings.length}</strong>
        </div>
        <div className="metric">
          <span className="muted">Flagged</span>
          <strong style={{ color: flaggedCount > 0 ? 'var(--warn)' : 'inherit' }}>
            {flaggedCount}
          </strong>
        </div>
      </section>

      {/* Portfolio-level flags */}
      {data.flags.length > 0 && (
        <div
          className="panel stack"
          style={{ background: 'rgba(215,166,76,0.07)', borderColor: 'rgba(215,166,76,0.3)' }}
        >
          <strong style={{ color: 'var(--warn)' }}>Portfolio Alerts</strong>
          {data.flags.map((flag, i) => (
            <p key={i} className="muted" style={{ margin: 0, fontSize: 13 }}>
              ⚠ {flag}
            </p>
          ))}
        </div>
      )}

      {/* Holdings table */}
      <div className="panel table-wrap">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 }}>
          <h2 style={{ margin: 0 }}>Holdings</h2>
          <button className="button" onClick={onReset} style={{ fontSize: 12 }}>
            New Upload
          </button>
        </div>
        <table>
          <thead>
            <tr>
              <th>Ticker</th>
              <th>Shares</th>
              <th>Cost Basis</th>
              <th>Model Score</th>
              <th>Percentile</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {data.holdings.map((row, i) => {
              const pct = row.score?.percentile_rank ?? null
              const scoreClass = pct === null ? '' : pct >= 0.75 ? 'good' : pct < 0.25 ? 'bad' : ''
              return (
                <tr key={i}>
                  <td><strong>{row.ticker}</strong></td>
                  <td>{row.shares.toLocaleString()}</td>
                  <td>${row.cost_basis.toLocaleString(undefined, { maximumFractionDigits: 0 })}</td>
                  <td>
                    {row.score ? (
                      <span className={`badge ${scoreClass}`}>
                        {row.score.predicted_sharpe.toFixed(3)}
                      </span>
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td>
                    {pct !== null ? (
                      <PercentileBar value={pct} />
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </td>
                  <td>
                    {row.flags.length > 0 ? (
                      <div className="stack" style={{ gap: 4 }}>
                        {row.flags.map((flag, j) => (
                          <span key={j} className="badge bad" style={{ fontSize: 11 }}>{flag}</span>
                        ))}
                      </div>
                    ) : row.score ? (
                      <span className="badge good" style={{ fontSize: 11 }}>Clean</span>
                    ) : (
                      <span className="muted" style={{ fontSize: 12 }}>Not in universe</span>
                    )}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      {/* Look-through exposure */}
      {etfHoldings.length > 0 && data.lookThrough.length > 0 && (
        <div className="panel stack">
          <h2 style={{ margin: 0 }}>Look-Through Exposure</h2>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            Top underlying positions after decomposing ETF holdings ({etfHoldings.map((h) => h.ticker).join(', ')}).
          </p>
          <table>
            <thead>
              <tr>
                <th>Underlying Ticker</th>
                <th>Effective Weight</th>
              </tr>
            </thead>
            <tbody>
              {data.lookThrough.slice(0, 10).map((row, i) => (
                <tr key={i}>
                  <td><strong>{row.ticker}</strong></td>
                  <td>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <div
                        style={{
                          height: 6,
                          width: `${Math.round(row.weight * 100 * 4)}px`,
                          background: 'var(--accent)',
                          borderRadius: 3,
                          minWidth: 4,
                          maxWidth: 120,
                        }}
                      />
                      <span>{(row.weight * 100).toFixed(1)}%</span>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function PercentileBar({ value }: { value: number }) {
  const pct = Math.round(value * 100)
  const color = value >= 0.75 ? 'var(--accent)' : value < 0.25 ? 'var(--bad)' : 'var(--warn)'
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div
        style={{
          width: 60,
          height: 5,
          background: 'var(--line)',
          borderRadius: 3,
          overflow: 'hidden',
        }}
      >
        <div style={{ width: `${pct}%`, height: '100%', background: color, borderRadius: 3 }} />
      </div>
      <span className="muted" style={{ fontSize: 11 }}>{pct}th</span>
    </div>
  )
}
