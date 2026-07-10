import { NextRequest, NextResponse } from 'next/server'
import { canUsePortfolio } from '@/lib/access'
import { diagnosePortfolio, parseBrokerCsv, type UniverseScore } from '@/lib/portfolio'
import { supabaseAdmin } from '@/lib/supabase'
import { getServerTier } from '@/lib/tier'

export async function POST(req: NextRequest) {
  const tier = await getServerTier()
  if (!canUsePortfolio(tier)) {
    return NextResponse.json({ error: 'Portfolio diagnostics require Pro access' }, { status: 402 })
  }

  const { csv } = await req.json() as { csv?: string }
  if (!csv) return NextResponse.json({ error: 'csv required' }, { status: 400 })

  let holdings
  try {
    holdings = parseBrokerCsv(csv)
  } catch (err) {
    return NextResponse.json({ error: err instanceof Error ? err.message : String(err) }, { status: 400 })
  }

  let scores: UniverseScore[] = []
  if (supabaseAdmin) {
    const { data } = await supabaseAdmin
      .from('daily_universe_scores')
      .select('ticker,predicted_sharpe,percentile_rank,veto_passed,veto_reason')
      .order('eval_date', { ascending: false })
      .in('ticker', holdings.map((h) => h.ticker))
    scores = data ?? []
  }

  return NextResponse.json({ diagnostic: diagnosePortfolio(holdings, scores) })
}
