# War Room

An S&P 500 screener that scores every stock daily with XGBoost, has five AI
agents debate the best candidates, and passes every trade through fixed safety
rules before it reaches a paper-trading account. It also tracks how each
published pick did against the S&P 500, and includes a web dashboard
(SignalForge).

> **Status: retired.** It only ever traded paper money, and its picks did not
> beat the S&P 500. The code stays up for the engineering: validation that
> doesn't peek at the future, and safety rules an AI model can't talk its way
> past. Nothing here is investment advice.

## How it works

```
                       ┌─────────────────────────────────────────────┐
 FRED · yfinance ─────►│ screener.py                                 │
 Finnhub               │  trend filter → XGBoost scoring → LLM veto  │──► outputs/screener_<date>.csv
                       └──────────────────────┬──────────────────────┘    Supabase daily_universe_scores
                                              ▼
                       ┌─────────────────────────────────────────────┐
                       │ pipeline.py                                 │
                       │  research → 5-agent debate → Boss verdict   │
                       │  → judge (hold/sell/reduce) → allocator     │──► Alpaca paper orders
                       │  → deterministic safety gate → execution    │    Supabase agent_verdicts
                       └──────────────────────┬──────────────────────┘    war_room.db audit log
                                              ▼
                       ┌─────────────────────────────────────────────┐
                       │ signal_tracker.py                           │
                       │  5d/21d/63d forward returns vs SPY for      │──► Supabase signal_performance
                       │  every published pick                       │
                       └─────────────────────────────────────────────┘
```

**Model.** Two XGBoost regressors (forward return and forward volatility,
composed into an expected-Sharpe score), Optuna-tuned on a temporal split,
walk-forward validated with a 65-day embargo, time-decay sample weights, and a
time-varying FRED macro block lagged 30 days for publication lag. A confidence
gate warns when the rolling out-of-sample IC drops below threshold.

**Agents.** Technician, Fundamentalist, Macro, Bear, and Risk debate each
candidate over two rounds (Groq Llama 3.3 / Gemini 2.5 Flash with
cross-provider fallback), a conditional bull rebuttal answers strong bear
cases, and a Boss agent issues the verdict. Conviction is computed
deterministically from the Boss sub-scores.

**Safety.** Every order passes a deterministic 9-rule gate (`safety_gate.py`):
fail-closed on incomplete broker state, conviction floor, position/crypto/
sector caps, daily trade limit, drawdown circuit breaker, and a cash-reserve
floor. LLM output never reaches the broker without passing it.

## Components

| Path | Purpose |
|---|---|
| `screener.py` | Daily scoring pipeline: universe → features → model → veto → publish |
| `train.py` | Weekly retrain with walk-forward validation |
| `pipeline.py` | Agent debates, portfolio judge, allocation, order execution |
| `signal_tracker.py` | Follow-forward returns for every published pick |
| `daily_driver.py` | Idempotent launchd entrypoint (sleep/wake-safe scheduling) |
| `master_scheduler.py` | APScheduler alternative for always-on hosts |
| `safety_gate.py` | Deterministic pre-trade rule checks (self-testing) |
| `broker.py` | Alpaca paper-trading interface |
| `performance.py` | SQLite audit log and analytics (`war_room.db`) |
| `SignalForge/` | Next.js dashboard: signals, verdicts, portfolio X-ray (Clerk + Stripe + Supabase) |
| `deploy/` | launchd services and the Claude-based daily supervisor |

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env          # fill in keys (all free tiers)

.venv/bin/python train.py     # build the model (~30-60 min first run)
.venv/bin/python screener.py  # score today's universe
.venv/bin/python pipeline.py  # debates + paper trades
```

The safety rules can be checked on their own, with no keys or installs:

```bash
python3 safety_gate.py        # runs 10 rule tests
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — model design, agent debate
  flow, safety-gate rules, data flow
- [docs/operations.md](docs/operations.md) — daily timeline, scheduling model,
  logs, failure modes, runbook
- [deploy/README.md](deploy/README.md) — macOS launchd install (sleep/wake-safe)
- [SignalForge/README.md](SignalForge/README.md) — dashboard setup and routes

## Known limitations

- Training uses **current** S&P 500 constituents — survivorship bias inflates
  historical validation metrics. Treat walk-forward numbers as an upper bound;
  the follow-forward tracker (`signal_tracker.py`) is the unbiased record.
- Fundamentals and sentiment are collected but not consumed by the model
  (a single XGBoost can only score features it was trained on); they await a
  second-stage ranker.
- The crypto path is scaffolding — `crypto_screener.py` is not implemented.
