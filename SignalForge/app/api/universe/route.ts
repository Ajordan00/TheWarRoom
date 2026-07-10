import { NextResponse } from 'next/server'
import { gateUniverseRow } from '@/lib/access'
import { supabaseAdmin } from '@/lib/supabase'
import { getServerTier } from '@/lib/tier'

const fallbackRows = [
  { rank: 1, ticker: 'MSFT', predicted_sharpe: 1.18, percentile_rank: 1, veto_passed: true, shap_drivers: { positive: [{ feat: 'return_6m', val: 0.08 }], negative: [] } },
  { rank: 2, ticker: 'NVDA', predicted_sharpe: 1.02, percentile_rank: 0.93, veto_passed: true, shap_drivers: { positive: [{ feat: 'rank_return_3m', val: 0.06 }], negative: [] } },
  { rank: 3, ticker: 'AVGO', predicted_sharpe: 0.91, percentile_rank: 0.89, veto_passed: true, shap_drivers: { positive: [{ feat: 'sector_rel_return_6m', val: 0.04 }], negative: [] } },
]

export async function GET() {
  const tier = await getServerTier()

  if (!supabaseAdmin) {
    return NextResponse.json({ rows: fallbackRows.map((row) => gateUniverseRow(row, tier)), source: 'fallback' })
  }

  // Pin to the single most recent eval_date. Without this, if the latest day
  // has fewer than 15 veto-passed rows, stale rows from older dates would fill
  // the remainder of the response.
  const { data: latest, error: dateError } = await supabaseAdmin
    .from('daily_universe_scores')
    .select('eval_date')
    .order('eval_date', { ascending: false })
    .limit(1)

  if (dateError) return NextResponse.json({ error: dateError.message }, { status: 500 })
  if (!latest?.length) {
    return NextResponse.json({ rows: fallbackRows.map((row) => gateUniverseRow(row, tier)), source: 'fallback' })
  }

  const { data, error } = await supabaseAdmin
    .from('daily_universe_scores')
    .select('*')
    .eq('eval_date', latest[0].eval_date)
    // Never surface tickers the risk veto flagged (bankruptcy/fraud/delisting).
    .eq('veto_passed', true)
    .order('predicted_sharpe', { ascending: false })
    .limit(15)

  if (error) return NextResponse.json({ error: error.message }, { status: 500 })

  const rows = (data ?? []).map((row, index) => gateUniverseRow({ ...row, rank: index + 1 }, tier))
  return NextResponse.json({ rows, source: 'supabase' })
}
