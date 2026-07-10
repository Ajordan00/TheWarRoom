export type AccessTier = 'free' | 'pro'

export function normalizeTier(value?: string | null): AccessTier {
  return value === 'pro' ? 'pro' : 'free'
}

const FREE_VISIBLE_RANKS = 3

export function canSeeRank(rank: number, tier: AccessTier): boolean {
  return tier === 'pro' || rank <= FREE_VISIBLE_RANKS
}

export function canUsePortfolio(tier: AccessTier): boolean {
  return tier === 'pro'
}

export function gateUniverseRow<T extends { rank?: number; percentile_rank?: number; shap_drivers?: unknown }>(
  row: T,
  tier: AccessTier,
): T & { locked: boolean } {
  const rank = row.rank ?? Math.max(1, Math.round((1 - Number(row.percentile_rank ?? 0)) * 100))
  const locked = !canSeeRank(rank, tier)
  return {
    ...row,
    locked,
    shap_drivers: locked ? null : row.shap_drivers,
  }
}
