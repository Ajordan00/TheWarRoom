// On-demand ingest trigger — same logic as the cron job, available via POST.
// Requires CRON_SECRET header for authorization.

import { NextRequest, NextResponse } from 'next/server'
import { runIngest, maxDuration } from '@/lib/ingest'

export { maxDuration }

export async function POST(req: NextRequest) {
  const expected = process.env.CRON_SECRET
  const secret = req.headers.get('authorization')?.replace('Bearer ', '')
  // Fail closed: reject when the secret is unconfigured (undefined === undefined).
  if (!expected || secret !== expected) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 })
  }

  try {
    const result = await runIngest()
    return NextResponse.json({ ok: true, ...result })
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    console.error('[ingest-now]', message)
    return NextResponse.json({ error: message }, { status: 500 })
  }
}
