import { NextRequest, NextResponse } from 'next/server'
import Stripe from 'stripe'
import { setUserTierPro } from '@/lib/tier'
import { requireSupabaseAdmin } from '@/lib/supabase'

function getStripe() {
  const key = process.env.STRIPE_SECRET_KEY
  if (!key) throw new Error('STRIPE_SECRET_KEY not configured')
  return new Stripe(key)
}

export async function POST(req: NextRequest) {
  const stripe = getStripe()
  const body = await req.text()
  const sig = req.headers.get('stripe-signature')!

  let event: Stripe.Event
  try {
    event = stripe.webhooks.constructEvent(body, sig, process.env.STRIPE_WEBHOOK_SECRET!)
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err)
    return NextResponse.json({ error: `Webhook signature failed: ${message}` }, { status: 400 })
  }

  if (event.type === 'checkout.session.completed') {
    const session = event.data.object as Stripe.Checkout.Session
    const clerkUserId = session.metadata?.clerkUserId
    const email = session.customer_email
    const stripeCustomerId = session.customer as string

    if (!clerkUserId) {
      console.error('[webhook] No clerkUserId in session metadata')
      return NextResponse.json({ error: 'Missing clerkUserId' }, { status: 400 })
    }

    // 1. Promote tier in Clerk publicMetadata
    await setUserTierPro(clerkUserId)

    // 2. Upsert user record in Supabase. We MUST persist stripe_customer_id so a
    //    later `customer.subscription.deleted` can find this user to downgrade.
    //    If the session lacked an email, resolve it from the Stripe customer so
    //    the (NOT NULL, unique) email column is always populated.
    let resolvedEmail = email
    if (!resolvedEmail && stripeCustomerId) {
      try {
        const customer = await stripe.customers.retrieve(stripeCustomerId)
        const isDeleted = (customer as Stripe.DeletedCustomer).deleted === true
        if (!isDeleted) resolvedEmail = (customer as Stripe.Customer).email ?? undefined
      } catch (err) {
        console.error('[webhook] Could not resolve customer email:', err)
      }
    }

    if (resolvedEmail) {
      const db = requireSupabaseAdmin()
      await db.from('users').upsert(
        { id: clerkUserId, email: resolvedEmail, stripe_customer_id: stripeCustomerId, tier: 'pro' },
        { onConflict: 'id' },
      )
    } else {
      console.error('[webhook] No email available for', clerkUserId, '— users row NOT written; downgrade may fail.')
    }
  }

  if (event.type === 'customer.subscription.deleted') {
    // Subscription cancelled — downgrade to free
    const subscription = event.data.object as Stripe.Subscription
    const customerId = subscription.customer as string

    const db = requireSupabaseAdmin()
    const { data: users } = await db
      .from('users')
      .select('id')
      .eq('stripe_customer_id', customerId)
      .limit(1)

    if (users?.length) {
      const clerkUserId = users[0].id
      const { clerkClient } = await import('@clerk/nextjs/server')
      const client = await clerkClient()
      await client.users.updateUserMetadata(clerkUserId, { publicMetadata: { tier: 'free' } })
      await db.from('users').update({ tier: 'free' }).eq('id', clerkUserId)
    }
  }

  return NextResponse.json({ received: true })
}
