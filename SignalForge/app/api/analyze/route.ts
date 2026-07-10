import { NextRequest, NextResponse } from 'next/server'
import { getServerTier } from '@/lib/tier'

export async function POST(req: NextRequest) {
  const tier = await getServerTier()
  if (tier !== 'pro') {
    return NextResponse.json({ error: 'Analysis requires Pro access' }, { status: 402 })
  }

  const body = await req.json() as { ticker?: string }
  if (!body.ticker) {
    return NextResponse.json({ error: 'ticker required' }, { status: 400 })
  }

  // Phase 3: LLM narrative generation will be wired here
  return NextResponse.json({ ticker: body.ticker, narrative: null, status: 'pending' })
}
