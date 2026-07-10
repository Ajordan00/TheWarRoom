// lib/ingest.ts
// Reads the latest rows from daily_universe_scores (written by Python screener)
// and syncs them into the signals table with the spec-compliant schema.
// Called by both the Vercel cron job and the on-demand ingest endpoint.

import { requireSupabaseAdmin } from './supabase'

export const maxDuration = 60

export async function runIngest(): Promise<{ inserted: number; date: string }> {
  const db = requireSupabaseAdmin()

  // Pull the most recent screener date available
  const { data: latest } = await db
    .from('daily_universe_scores')
    .select('eval_date')
    .order('eval_date', { ascending: false })
    .limit(1)

  if (!latest?.length) {
    return { inserted: 0, date: '' }
  }

  const latestDate = latest[0].eval_date

  // Fetch all rows for that date that passed the risk veto. Vetoed tickers
  // (bankruptcy/fraud/delisting risk) must never reach the signals table.
  const { data: rows, error } = await db
    .from('daily_universe_scores')
    .select('*')
    .eq('eval_date', latestDate)
    .eq('veto_passed', true)
    .order('predicted_sharpe', { ascending: false })

  if (error) throw new Error(`Source fetch failed: ${error.message}`)
  if (!rows?.length) return { inserted: 0, date: latestDate }

  // Map to signals schema
  const signals = rows.map((row: Record<string, unknown>, idx: number) => ({
    date: latestDate,
    ticker: row.ticker,
    score: row.predicted_sharpe,
    rank: idx + 1,
    sector: row.sector ?? null,
    regime: row.regime ?? null,
    vix: row.vix ?? null,
    shap_json: row.shap_drivers ?? null,
    narrative: null,
  }))

  const { error: upsertError, count } = await db
    .from('signals')
    .upsert(signals, { onConflict: 'date,ticker', count: 'exact' })

  if (upsertError) throw new Error(`Upsert failed: ${upsertError.message}`)

  return { inserted: count ?? signals.length, date: latestDate }
}
