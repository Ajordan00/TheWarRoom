export type Holding = {
  ticker: string
  shares: number
  cost_basis_per_share: number
  market_price?: number
}

export type UniverseScore = {
  ticker: string
  predicted_sharpe: number
  percentile_rank: number
  veto_passed: boolean
  veto_reason?: string | null
}

export type PortfolioDiagnostic = {
  totalCostBasis: number
  holdings: Array<Holding & {
    cost_basis: number
    score?: UniverseScore
    flags: string[]
  }>
  lookThrough: Array<{ ticker: string; weight: number }>
  flags: string[]
}

const ETF_COMPONENTS: Record<string, Array<{ ticker: string; weight: number }>> = {
  SPY: [
    { ticker: 'MSFT', weight: 0.071 },
    { ticker: 'AAPL', weight: 0.061 },
    { ticker: 'NVDA', weight: 0.058 },
    { ticker: 'AMZN', weight: 0.037 },
    { ticker: 'META', weight: 0.025 },
  ],
  QQQ: [
    { ticker: 'MSFT', weight: 0.087 },
    { ticker: 'AAPL', weight: 0.078 },
    { ticker: 'NVDA', weight: 0.073 },
    { ticker: 'AMZN', weight: 0.052 },
    { ticker: 'AVGO', weight: 0.046 },
  ],
  VTI: [
    { ticker: 'MSFT', weight: 0.062 },
    { ticker: 'AAPL', weight: 0.053 },
    { ticker: 'NVDA', weight: 0.05 },
    { ticker: 'AMZN', weight: 0.032 },
    { ticker: 'META', weight: 0.022 },
  ],
}

export function parseBrokerCsv(csv: string): Holding[] {
  const lines = csv.trim().split(/\r?\n/).filter(Boolean)
  if (lines.length < 2) return []

  const headers = splitCsvLine(lines[0]).map(normalizeHeader)
  const tickerIdx = findColumn(headers, ['ticker', 'symbol'])
  const sharesIdx = findColumn(headers, ['shares', 'quantity', 'qty'])
  const costIdx = findColumn(headers, ['cost_basis_per_share', 'cost basis per share', 'average cost', 'avg cost', 'cost'])

  if (tickerIdx < 0 || sharesIdx < 0) {
    throw new Error('CSV needs ticker/symbol and shares/quantity columns')
  }

  return lines.slice(1).map((line) => {
    const cells = splitCsvLine(line)
    const shares = toNumber(cells[sharesIdx])
    const cost = costIdx >= 0 ? toNumber(cells[costIdx]) : 0
    return {
      ticker: String(cells[tickerIdx] ?? '').trim().toUpperCase(),
      shares,
      cost_basis_per_share: cost,
    }
  }).filter((row) => row.ticker && row.shares > 0)
}

export function diagnosePortfolio(holdings: Holding[], scores: UniverseScore[]): PortfolioDiagnostic {
  // `scores` arrives ordered newest eval_date first and may contain multiple
  // rows per ticker. Keep the FIRST (newest) occurrence — a plain Map built from
  // .map() would let older rows overwrite newer ones.
  const scoreMap = new Map<string, UniverseScore>()
  for (const score of scores) {
    if (!scoreMap.has(score.ticker)) scoreMap.set(score.ticker, score)
  }
  const totalCostBasis = holdings.reduce((sum, h) => sum + h.shares * h.cost_basis_per_share, 0)
  const lookThroughWeights = new Map<string, number>()
  const flags: string[] = []

  const enriched = holdings.map((holding) => {
    const ticker = holding.ticker.toUpperCase()
    const cost_basis = holding.shares * holding.cost_basis_per_share
    const holdingWeight = totalCostBasis > 0 ? cost_basis / totalCostBasis : 0
    const score = scoreMap.get(ticker)
    const rowFlags: string[] = []

    if (score && !score.veto_passed) rowFlags.push(`Risk veto: ${score.veto_reason ?? 'restricted asset'}`)
    if (score && score.percentile_rank < 0.25) rowFlags.push('Bottom quartile model rank')
    if (!score) rowFlags.push('No current War Room score')

    const components = ETF_COMPONENTS[ticker]
    if (components) {
      for (const component of components) {
        lookThroughWeights.set(
          component.ticker,
          (lookThroughWeights.get(component.ticker) ?? 0) + holdingWeight * component.weight,
        )
      }
    } else {
      lookThroughWeights.set(ticker, (lookThroughWeights.get(ticker) ?? 0) + holdingWeight)
    }

    return { ...holding, ticker, cost_basis, score, flags: rowFlags }
  })

  const lookThrough = Array.from(lookThroughWeights.entries())
    .map(([ticker, weight]) => ({ ticker, weight }))
    .sort((a, b) => b.weight - a.weight)

  const topExposure = lookThrough[0]
  if (topExposure && topExposure.weight > 0.15) {
    flags.push(`${topExposure.ticker} exceeds 15% look-through exposure`)
  }

  const restricted = enriched.filter((row) => row.score && !row.score.veto_passed)
  if (restricted.length) flags.push(`${restricted.length} holding(s) failed the event-risk veto`)

  return { totalCostBasis, holdings: enriched, lookThrough, flags }
}

function normalizeHeader(value: string): string {
  return value.trim().toLowerCase().replace(/[$]/g, '')
}

function findColumn(headers: string[], names: string[]): number {
  return headers.findIndex((header) => names.includes(header))
}

function toNumber(value: string | undefined): number {
  return Number(String(value ?? '').replace(/[$,%"]/g, '').trim()) || 0
}

function splitCsvLine(line: string): string[] {
  const cells: string[] = []
  let current = ''
  let quoted = false

  for (const char of line) {
    if (char === '"') {
      quoted = !quoted
    } else if (char === ',' && !quoted) {
      cells.push(current)
      current = ''
    } else {
      current += char
    }
  }
  cells.push(current)
  return cells
}
