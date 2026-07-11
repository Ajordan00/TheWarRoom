# Architecture

War Room is three cooperating layers: a quantitative screener that ranks the
S&P 500 daily, an LLM agent layer that debates the top candidates and manages
a paper portfolio, and a tracking/SaaS layer that records what happened to
every published pick.

## 1. Screener (`screener.py`)

Runs each trading morning before the open.

1. **Universe** — current S&P 500 constituents scraped from Wikipedia
   (`universe.py`). *Known limitation: current constituents introduce
   survivorship bias into historical validation; see below.*
2. **Layer 1 — structural trend filter** — price above the 200-day SMA and
   above $10. Roughly halves the universe.
3. **Layer 2 — model scoring** — the feature matrix (below) is scored by the
   trained model; the full ranked universe is retained for the dashboard, the
   top 30 advance as candidates.
4. **Layer 3 — LLM veto gate** — recent headlines for each candidate are
   screened for catastrophic event risk only (bankruptcy, fraud, delisting,
   catastrophic recalls). Vetoed tickers are excluded from publication and
   flagged in the database.
5. **Publish** — top 15 written to `outputs/screener_<date>.csv` and upserted
   to Supabase `daily_universe_scores` with SHAP attribution for the leaders.

## 2. Model (`model.py`, `features.py`, `train.py`)

**Target.** Forward 60-trading-day return and forward volatility are predicted
by two separate XGBoost regressors (`DecoupledSharpeModel`); the score is
`expected_return / expected_volatility` — an expected-Sharpe ranking, kept
decoupled so quiet-volatility regimes don't explode the label.

**Features (24).** Momentum (1/3/6/12-month returns and cross-sectional
ranks), mean-reversion context (52-week high/low distance, Wilder RSI),
volatility (20-day realized, ratio vs 252-day), sector-relative momentum, and
a time-varying macro block (fed funds, CPI YoY, 10y-2y spread, WTI,
unemployment, VIX) joined by date from FRED history and uniformly lagged 30
calendar days for publication lag, plus a 5-state macro regime derived from
that lagged block.

**Hygiene.**
- Imputation uses same-date cross-sectional medians (no look-ahead).
- Optuna hyperparameter search validates on a temporal 80/20 date split.
- Walk-forward validation (504-day train, 63-day test, 65-day embargo so
  forward-return labels never overlap the test window) writes
  `outputs/validation_log.json`.
- A **confidence gate** warns on every screener run while the rolling
  out-of-sample IC of the last 3 folds is below 0.02.
- Time-decay sample weights emphasize recent history in training.

**Survivorship bias.** Training on today's constituents inflates walk-forward
metrics — treat them as an upper bound. The unbiased record is the
follow-forward tracker, which measures only what was actually published.

## 3. Agent layer (`pipeline.py`, `debate_agent.py`)

For each candidate (top 10 by score plus all held positions):

| Agent | Role | Round 2 |
|---|---|---|
| Technician | Price action, momentum, volume only | skips |
| Fundamentalist | Business quality, valuation, earnings | rebuts |
| Macro | Regime favorability for this trade type | rebuts |
| Bear | Mandatory adversary; may flag a `fatal_flaw` | rebuts |
| Risk | No directional vote; sets a position-size **ceiling** | skips |

A strong bear case (conviction ≥ 7 or a fatal flaw) triggers a two-sentence
**bull rebuttal**. The **Boss** then scores the debate; conviction is computed
deterministically in Python:

```
conviction = mean(technical, fundamental, macro, catalyst) − bear × penalty
penalty    = 0.30 if the fatal flaw was addressed, else 0.50
verdict    = enter (≥5) | watchlist | pass (<3)
```

LLM calls route per-agent across Groq (Llama 3.3 70B / 3.1 8B) and Gemini 2.5
Flash with cross-provider fallback (`model_routing.py`, `llm_client.py`). Any
provider failure yields an inert `is_fallback` verdict that can never trade.

**Portfolio management.** A judge agent reviews each held position
(HOLD / SELL / REDUCE with a deterministic validity guard on its output), an
allocator sizes new entries under sector/crypto/cash constraints and the Risk
agent's ceiling, and a SPY sweep parks idle cash when the judge prefers market
exposure.

## 4. Safety gate (`safety_gate.py`)

Deterministic, self-testing, and final — LLM output cannot reach the broker
without passing it:

| # | Rule | Action |
|---|---|---|
| 0 | Portfolio state incomplete or unreliable | block (fail closed) |
| 1 | Non-buy verdict | block |
| 2 | Fallback verdict (LLM outage) | block |
| 3 | Conviction below floor (5) | block |
| 4 | Position size above cap (5%) | shrink + warn |
| 5 | Crypto exposure above cap (10%) | block |
| 6 | Daily trade limit reached (5) | block |
| 7 | Drawdown circuit breaker (15% from peak) | block |
| 8 | Cash reserve floor (20%) | shrink or block |

The pipeline submits the *smaller* of the allocator's notional and the
gate-approved size, and aborts all buying whenever broker state is unreadable.

## 5. Tracking (`signal_tracker.py`, `performance.py`)

- **Follow-forward tracker** — for every published pick, realized 5/21/63
  trading-day close-to-close returns vs SPY over identical windows, upserted
  to Supabase `signal_performance`. This is the product's honest track record.
- **SQLite audit log** (`war_room.db`) — every debate transcript, boss
  verdict, execution attempt (including blocks and their reasons), and closed
  position with entry-time conviction/regime for attribution analytics.

## 6. Dashboard (`SignalForge/`)

Next.js 16 app: tier-gated signal feed (free: top 3, Pro: top 10 with SHAP and
debate verdicts), portfolio X-ray against the model universe, Stripe
subscriptions with Clerk auth. Reads only veto-passed rows pinned to the
latest evaluation date.

## Data flow

```
FRED ─┐                       ┌→ outputs/screener_<date>.csv
yfinance ──→ screener.py ─────┼→ Supabase: daily_universe_scores
Finnhub ─┘        │           └→ SQLite: screener_runs
                  ▼
             pipeline.py ─────┬→ Alpaca (paper orders)
                  │           ├→ Supabase: agent_verdicts
                  │           └→ SQLite: transcripts, verdicts, executions
                  ▼
           signal_tracker.py ─┬→ Supabase: signals, signal_performance
                              └→ SQLite: position_outcomes
```
