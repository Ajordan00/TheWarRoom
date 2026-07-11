# SignalForge

Next.js dashboard for War Room signals: daily model picks with SHAP
attribution, agent debate verdicts (Pro tier), and a portfolio X-ray that
diagnoses uploaded brokerage CSVs against the current model universe.

## Stack

Next.js 16 · Clerk (auth + tier metadata) · Stripe (subscriptions) ·
Supabase (Postgres, populated by the Python backend) · Tailwind 4

## Routes

| Route | Purpose |
|---|---|
| `/` | Landing page |
| `/dashboard` | Signal feed (top 3 free / top 10 Pro) + agent verdicts |
| `/portfolio` | Portfolio X-ray: CSV upload → veto flags, rank checks, ETF look-through |
| `/api/universe` | Latest scored universe (veto-filtered, tier-gated) |
| `/api/portfolio/analyze` | Holdings diagnostic (Pro) |
| `/api/checkout` · `/api/stripe/webhook` | Stripe subscription lifecycle |
| `/api/cron/ingest` · `/api/ingest-now` | Sync `daily_universe_scores` → `signals` (CRON_SECRET-gated) |
| `/api/alerts` | High-conviction bearish alerts (Pro) |

## Setup

```bash
npm install
cp .env.example .env.local    # Clerk, Stripe, Supabase keys
npm run dev
```

Database schema lives in `supabase/migrations/` (run in the Supabase SQL
editor in order). The Vercel cron in `vercel.json` triggers ingest at
11:30 UTC on weekdays, after the Python screener publishes.
