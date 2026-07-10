// Vercel cron job — runs on a schedule to sync screener output → signals table.
// Add to vercel.json: { "crons": [{ "path": "/api/cron/ingest", "schedule": "30 11 * * 1-5" }] }
// (11:30 UTC = 06:30 ET, right after the Railway equity screener finishes)

import { NextRequest, NextResponse } from 'next/server'
import { runIngest, maxDuration } from '@/lib/ingest'

export { maxDuration }

export async function GET(req: NextRequest) {
  const expected = process.env.CRON_SECRET
  const secret = req.headers.get('authorization')?.replace('Bearer ', '')
  // Fail closed: if the secret is not configured, reject everything rather than
  // letting `undefined === undefined` authorize an anonymous request.
  if (!expected || secret !== expected) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })
  }

  try {
    const result = await runIngest()
    return NextResponse.json({ ok: true, ...result })
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    console.error('[cron/ingest]', message)
    return NextResponse.json({ error: message }, { status: 500 })
  }
}
