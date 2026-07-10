// lib/supabase.ts
// ─────────────────────────────────────────────────────────────
// Two clients:
//   supabase        — browser/server client, respects RLS (use in UI + API routes)
//   supabaseAdmin   — service role, bypasses RLS (use ONLY in cron jobs + scraper)
// ─────────────────────────────────────────────────────────────

import { createClient } from '@supabase/supabase-js'

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL
const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY
const supabaseServiceKey = process.env.SUPABASE_SERVICE_ROLE_KEY

if (!supabaseUrl || !supabaseAnonKey) {
  console.warn('Missing NEXT_PUBLIC_SUPABASE_URL or NEXT_PUBLIC_SUPABASE_ANON_KEY')
}

// RLS-respecting client — safe to use in browser and regular API routes
export const supabase = supabaseUrl && supabaseAnonKey
  ? createClient(supabaseUrl, supabaseAnonKey)
  : null

// Service role client — bypasses RLS. NEVER expose to browser.
// Only import this in: /app/api/cron/*, /lib/scraper.ts, /lib/queue.ts
export const supabaseAdmin = supabaseUrl && supabaseServiceKey
  ? createClient(supabaseUrl, supabaseServiceKey, {
      auth: { persistSession: false },
    })
  : null

export function requireSupabaseAdmin() {
  if (!supabaseAdmin) {
    throw new Error('Missing NEXT_PUBLIC_SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY')
  }
  return supabaseAdmin
}
