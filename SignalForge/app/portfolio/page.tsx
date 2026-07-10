import { getServerTier } from '@/lib/tier'
import Link from 'next/link'
import { UpgradeButton } from '@/app/dashboard/UpgradeButton'
import { PortfolioXRay } from './PortfolioXRay'

export default async function PortfolioPage() {
  const tier = await getServerTier()

  return (
    <main className="shell">
      <div className="topbar" style={{ marginBottom: 18 }}>
        <div className="brand">
          <span className="muted">War Room</span>
          <h1 style={{ margin: 0 }}>Portfolio X-Ray</h1>
          <span className="muted">Diagnose your holdings against the War Room model</span>
        </div>
        <div className="nav">
          <Link className="button" href="/dashboard">← Dashboard</Link>
        </div>
      </div>

      {tier !== 'pro' ? (
        <div
          className="panel stack"
          style={{ maxWidth: 480, background: 'rgba(215,166,76,0.07)', borderColor: 'rgba(215,166,76,0.3)' }}
        >
          <h2 style={{ margin: 0, color: 'var(--warn)' }}>Pro Feature</h2>
          <p className="muted" style={{ margin: 0 }}>
            Portfolio X-Ray is available on the Pro plan. Upload your holdings CSV and get a full War Room
            diagnostic — model scores, percentile ranks, event-risk flags, and ETF look-through exposure.
          </p>
          <UpgradeButton />
        </div>
      ) : (
        <PortfolioXRay />
      )}
    </main>
  )
}
