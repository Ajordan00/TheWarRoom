import { auth, currentUser } from '@clerk/nextjs/server'

export type Tier = 'free' | 'pro'

export async function getServerTier(): Promise<Tier> {
  try {
    const { userId } = await auth()
    if (!userId) return 'free'
    const user = await currentUser()
    return user?.publicMetadata?.tier === 'pro' ? 'pro' : 'free'
  } catch {
    return 'free'
  }
}

export async function setUserTierPro(clerkUserId: string): Promise<void> {
  const { clerkClient } = await import('@clerk/nextjs/server')
  const client = await clerkClient()
  await client.users.updateUserMetadata(clerkUserId, {
    publicMetadata: { tier: 'pro' },
  })
}
