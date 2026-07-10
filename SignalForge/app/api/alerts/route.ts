import { NextResponse } from 'next/server'
import { supabaseAdmin } from '@/lib/supabase'
import { getServerTier } from '@/lib/tier'

export async function GET() {
  const tier = await getServerTier()
  if (tier !== 'pro') {
    return NextResponse.json({ alerts: [] })
  }

  if (!supabaseAdmin) {
    return NextResponse.json({ alerts: [] })
  }

  // Fetch the most recent agent verdicts flagged bearish with high conviction
  const { data } = await supabaseAdmin
    .from('agent_verdicts')
    .select('date,ticker,verdict,conviction,bear_thesis')
    .eq('verdict', 'bearish')
    .gte('conviction', 7)
    .order('date', { ascending: false })
    .limit(5)

  const alerts = (data ?? []).map((v) => ({
    date: v.date,
    ticker: v.ticker,
    message: `High-conviction bearish signal on ${v.ticker} (conviction: ${v.conviction}/10)`,
    detail: v.bear_thesis,
  }))

  return NextResponse.json({ alerts })
}
