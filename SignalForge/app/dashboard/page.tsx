import { getServerTier } from '@/lib/tier'
import { supabaseAdmin } from '@/lib/supabase'
import Link from 'next/link'
import { UpgradeButton } from './UpgradeButton'

const FREE_LIMIT = 3
const PRO_LIMIT = 10

export default async function Dashboard({
  searchParams,
}: {
  searchParams: Promise<{ upgraded?: string }>
}) {
  const params = await searchParams
  const tier = await getServerTier()

  // Fetch latest signals — both tiers get today's data, Pro just sees more
  let signals: Record<string, unknown>[] = []
  let signalDate = ''
  if (supabaseAdmin) {
    const { data: latest } = await supabaseAdmin
      .from('signals')
      .select('date')
      .order('date', { ascending: false })
      .limit(1)

    if (latest?.length) {
      signalDate = latest[0].date
      const { data } = await supabaseAdmin
        .from('signals')
        .select('*')
        .eq('date', signalDate)
        .order('rank', { ascending: true })
        .limit(tier === 'pro' ? PRO_LIMIT : FREE_LIMIT)
      signals = data ?? []
    }
  }

  // Fetch agent verdicts for Pro users
  let verdicts: Record<string, unknown>[] = []
  if (tier === 'pro' && supabaseAdmin && signalDate) {
    const { data } = await supabaseAdmin
      .from('agent_verdicts')
      .select('ticker,verdict,conviction,bull_thesis,bear_thesis,boss_summary')
      .eq('date', signalDate)
    verdicts = data ?? []
  }
  const verdictMap = new Map(verdicts.map((v) => [v.ticker as string, v]))

  const isUpgraded = params.upgraded === '1'

  return (
    <main className="shell">
      {isUpgraded && (
        <div className="panel" style={{ background: 'rgba(79,180,119,0.1)', borderColor: 'rgba(79,180,119,0.4)', marginBottom: 18 }}>
          <strong style={{ color: '#84d8a4' }}>Welcome to Pro!</strong> You now have access to all 10 signals, SHAP attribution, and War Room agent verdicts.
        </div>
      )}

      <div className="topbar" style={{ marginBottom: 18 }}>
        <div className="brand">
          <span className="muted">War Room Dashboard</span>
          <h1 style={{ margin: 0 }}>{tier === 'pro' ? 'Pro Intelligence Feed' : 'Signal Feed'}</h1>
          {signalDate && <span className="muted">Date: {signalDate}</span>}
        </div>
        <div className="nav">
          {tier === 'free' && <UpgradeButton />}
          {tier === 'pro' && <Link className="button" href="/portfolio">Portfolio X-Ray</Link>}
        </div>
      </div>

      {/* Metrics bar — Pro only (free has nothing meaningful to show here) */}
      {tier === 'pro' && signals.length > 0 && (
        <section className="grid metrics">
          <div className="metric">
            <span className="muted">Top Score</span>
            <strong>{Number(signals[0]?.score).toFixed(3)}</strong>
          </div>
          <div className="metric">
            <span className="muted">Regime</span>
            <strong>{(signals[0]?.regime as string) || '—'}</strong>
          </div>
          <div className="metric">
            <span className="muted">VIX</span>
            <strong>{signals[0]?.vix != null ? Number(signals[0].vix).toFixed(1) : '—'}</strong>
          </div>
          <div className="metric">
            <span className="muted">Signals Today</span>
            <strong>{signals.length}/{PRO_LIMIT}</strong>
          </div>
        </section>
      )}

      <div className="panel table-wrap">
        <h2>Today&apos;s Screener Output</h2>

        {tier === 'free' ? (
          /* ── FREE TABLE: rank + ticker only ── */
          <>
            <table>
              <thead>
                <tr>
                  <th>Rank</th>
                  <th>Ticker</th>
                </tr>
              </thead>
              <tbody>
                {signals.map((row, i) => (
                  <tr key={i}>
                    <td>{row.rank as number}</td>
                    <td><strong>{row.ticker as string}</strong></td>
                  </tr>
                ))}
                {/* Teaser rows 4-10 are locked */}
                {[4, 5, 6, 7, 8, 9, 10].map((n) => (
                  <tr key={`locked-${n}`} style={{ opacity: 0.4 }}>
                    <td>{n}</td>
                    <td><span className="badge">🔒 Pro</span></td>
                  </tr>
                ))}
                {signals.length === 0 && (
                  <tr>
                    <td colSpan={2} style={{ textAlign: 'center', color: 'var(--muted)', padding: '32px 0' }}>
                      No signals yet — screener runs weekday mornings at 06:30 ET.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            <div style={{ marginTop: 16, padding: '12px 0', borderTop: '1px solid var(--line)', color: 'var(--muted)', fontSize: 13 }}>
              Upgrade to Pro to unlock: predicted Sharpe scores · SHAP attribution drivers · sector data · War Room agent verdicts (Bullish/Neutral/Bearish + conviction score)
            </div>
          </>
        ) : (
          /* ── PRO TABLE: full data ── */
          <table>
            <thead>
              <tr>
                <th>Rank</th>
                <th>Ticker</th>
                <th>Sector</th>
                <th>Predicted Sharpe</th>
                <th>Top Driver</th>
                <th>War Room Verdict</th>
              </tr>
            </thead>
            <tbody>
              {signals.map((row, i) => {
                const ticker = row.ticker as string
                const shap = row.shap_json as { positive?: { feat: string; val: number }[] } | null
                const topDriver = shap?.positive?.[0]
                const verdict = verdictMap.get(ticker)

                return (
                  <tr key={i}>
                    <td>{row.rank as number}</td>
                    <td><strong>{ticker}</strong></td>
                    <td className="muted">{(row.sector as string) || '—'}</td>
                    <td>{Number(row.score).toFixed(4)}</td>
                    <td className="muted">
                      {topDriver ? `${topDriver.feat} (${topDriver.val > 0 ? '+' : ''}${topDriver.val.toFixed(3)})` : '—'}
                    </td>
                    <td>
                      {verdict ? <VerdictCell verdict={verdict} /> : <span className="muted">Pending</span>}
                    </td>
                  </tr>
                )
              })}
              {signals.length === 0 && (
                <tr>
                  <td colSpan={6} style={{ textAlign: 'center', color: 'var(--muted)', padding: '32px 0' }}>
                    No signals yet — screener runs weekday mornings at 06:30 ET.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        )}
      </div>

      {tier === 'free' && (
        <div className="panel stack" style={{ marginTop: 14, background: 'rgba(215,166,76,0.07)', borderColor: 'rgba(215,166,76,0.3)' }}>
          <h2 style={{ margin: 0, color: 'var(--warn)' }}>Upgrade to Pro — $30/mo</h2>
          <p className="muted">All 10 daily signals with predicted Sharpe scores, SHAP attribution drivers, sector data, and War Room agent verdicts — Bullish/Neutral/Bearish with a conviction score and bull/bear thesis.</p>
          <UpgradeButton />
        </div>
      )}
    </main>
  )
}

function VerdictCell({ verdict }: { verdict: Record<string, unknown> }) {
  const v = verdict.verdict as string
  const conviction = verdict.conviction as number
  const label = v ? v.charAt(0).toUpperCase() + v.slice(1) : '—'

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <span className={`badge ${v === 'bullish' ? 'good' : v === 'bearish' ? 'bad' : ''}`}>{label}</span>
      {conviction != null && (
        <span className="muted" style={{ fontSize: 11 }}>Conviction: {conviction}/10</span>
      )}
      {verdict.boss_summary && (
        <span style={{ fontSize: 11, color: 'var(--muted)', maxWidth: 280, lineHeight: 1.4, display: 'block' }}>
          {verdict.boss_summary as string}
        </span>
      )}
    </div>
  )
}
