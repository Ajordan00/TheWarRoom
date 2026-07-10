'use client'

import Link from 'next/link'
import { Show, SignUpButton } from '@clerk/nextjs'

export default function Home() {
  return (
    <main className="shell">
      <div className="topbar">
        <div className="brand">
          <span className="muted">AI-Powered Equity Intelligence</span>
          <h1>The War Room</h1>
          <span className="muted">XGBoost screener · Multi-agent debate · Portfolio X-Ray</span>
        </div>
        <nav className="nav">
          <Show when="signed-in">
            <Link className="button primary" href="/dashboard">Open Dashboard</Link>
          </Show>
          <Show when="signed-out">
            <Link className="button" href="/sign-in">Sign In</Link>
            <Link className="button primary" href="/sign-up">Get Started Free</Link>
          </Show>
        </nav>
      </div>

      <section className="grid metrics">
        <div className="metric">
          <span className="muted">Predictive Core</span>
          <strong>XGBoost</strong>
        </div>
        <div className="metric">
          <span className="muted">Event-Risk Gate</span>
          <strong>LLM Veto</strong>
        </div>
        <div className="metric">
          <span className="muted">Agent Debate</span>
          <strong>5 + Boss</strong>
        </div>
        <div className="metric">
          <span className="muted">Portfolio X-Ray</span>
          <strong>Pro</strong>
        </div>
      </section>

      <section className="grid content-grid">
        <div className="panel stack">
          <h2>How it works</h2>
          <p className="muted">Every weekday morning the model runs a three-layer pipeline across the S&amp;P 500 universe:</p>
          <ol style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 8, color: 'var(--muted)' }}>
            <li><strong style={{ color: 'var(--text)' }}>Trend filter</strong> — removes tickers below SMA(200) or under $10</li>
            <li><strong style={{ color: 'var(--text)' }}>XGBoost inference</strong> — ranks by predicted forward Sharpe ratio with SHAP attribution</li>
            <li><strong style={{ color: 'var(--text)' }}>LLM veto gate</strong> — flags bankruptcy, fraud, delisting, catastrophic events</li>
            <li><strong style={{ color: 'var(--text)' }}>Agent debate (Pro)</strong> — 5 specialist agents + Boss Bot produce a Bullish/Neutral/Bearish verdict with conviction score</li>
          </ol>
        </div>

        <div className="panel stack">
          <h2>Subscription Tiers</h2>
          <table>
            <thead>
              <tr>
                <th>Feature</th>
                <th>Free</th>
                <th>Pro</th>
              </tr>
            </thead>
            <tbody>
              <tr><td>Daily signals</td><td className="muted">Top 3, 24h delay</td><td style={{ color: 'var(--accent)' }}>Top 10, real-time</td></tr>
              <tr><td>SHAP drivers</td><td className="muted">—</td><td style={{ color: 'var(--accent)' }}>✓</td></tr>
              <tr><td>Agent verdict</td><td className="muted">—</td><td style={{ color: 'var(--accent)' }}>✓ Bullish/Neutral/Bearish + conviction</td></tr>
              <tr><td>Portfolio X-Ray</td><td className="muted">—</td><td style={{ color: 'var(--accent)' }}>✓ Up to 3 accounts</td></tr>
              <tr><td>Price</td><td className="muted">Free forever</td><td style={{ color: 'var(--accent)' }}>$30/mo</td></tr>
            </tbody>
          </table>
          <Show when="signed-out">
            <SignUpButton mode="redirect">
              <button className="button primary" style={{ width: '100%' }}>Start Free — No Card Required</button>
            </SignUpButton>
          </Show>
          <Show when="signed-in">
            <Link className="button primary" href="/dashboard" style={{ textAlign: 'center', display: 'block' }}>Go to Dashboard</Link>
          </Show>
          <p style={{ fontSize: 11, color: 'var(--muted)', margin: 0 }}>
            War Room outputs are for educational and informational purposes only. This is not investment advice.
          </p>
        </div>
      </section>
    </main>
  )
}
