-- War Room SaaS Schema — Migration 001
-- Run in Supabase SQL Editor (Dashboard > SQL Editor > New Query)
-- Safe to run multiple times (uses IF NOT EXISTS / OR REPLACE).

-- ── 1. users ───────────────────────────────────────────────────────────────────
create table if not exists users (
  id                 text primary key,   -- Clerk user ID (user_*)
  email              text unique not null,
  stripe_customer_id text,
  tier               text not null default 'free' check (tier in ('free', 'pro')),
  created_at         timestamptz not null default now()
);

-- ── 2. signals ─────────────────────────────────────────────────────────────────
-- One row per ticker per day from the screener.
create table if not exists signals (
  id         bigserial primary key,
  date       date not null,
  ticker     text not null,
  score      numeric,          -- predicted Sharpe
  rank       int,              -- 1 = highest Sharpe that day
  sector     text,
  regime     text,             -- e.g. 'Expansion', 'High Volatility'
  vix        numeric,
  shap_json  jsonb,            -- { positive: [{feat, val}], negative: [{feat, val}] }
  narrative  text,             -- LLM-generated rationale (Phase 3)
  created_at timestamptz not null default now(),
  unique (date, ticker)
);

create index if not exists signals_date_rank_idx on signals (date desc, rank asc);

-- ── 3. agent_verdicts ──────────────────────────────────────────────────────────
-- War Room debate outputs (multi-agent pipeline verdicts) for Pro display.
create table if not exists agent_verdicts (
  id              bigserial primary key,
  date            date not null,
  ticker          text not null,
  verdict         text check (verdict in ('bullish', 'neutral', 'bearish')),
  conviction      numeric,      -- Boss Bot score 1-10
  bull_thesis     text,
  bear_thesis     text,
  boss_summary    text,
  raw_json        jsonb,        -- full verdict payload
  created_at      timestamptz not null default now(),
  unique (date, ticker)
);

-- ── 4. portfolios ──────────────────────────────────────────────────────────────
create table if not exists portfolios (
  id            bigserial primary key,
  user_id       text not null references users(id) on delete cascade,
  account_label text not null default 'Main',
  account_type  text,          -- 'Taxable', 'Roth IRA', '401k', etc.
  uploaded_at   timestamptz not null default now(),
  holdings_json jsonb not null  -- canonical [{ticker, shares, cost_basis_per_share, asset_class}]
);

create index if not exists portfolios_user_idx on portfolios (user_id);

-- ── 5. portfolio_verdicts ──────────────────────────────────────────────────────
-- Per-holding War Room verdict for a specific portfolio upload.
create table if not exists portfolio_verdicts (
  id            bigserial primary key,
  portfolio_id  bigint not null references portfolios(id) on delete cascade,
  ticker        text not null,
  verdict       text check (verdict in ('bullish', 'neutral', 'bearish')),
  shap_summary  jsonb,
  generated_at  timestamptz not null default now()
);

-- ── 6. signal_performance ──────────────────────────────────────────────────────
-- Populated weekly by a cron job that evaluates past signals at 5d/21d horizons.
create table if not exists signal_performance (
  id               bigserial primary key,
  signal_id        bigint references signals(id) on delete cascade,
  eval_horizon     int,         -- days held: 5 or 21
  realized_return  numeric,     -- e.g. 0.0312 = 3.12%
  realized_sharpe  numeric,
  spy_return       numeric,     -- SPY return over same period
  alpha            numeric,     -- realized_return - spy_return
  evaluated_at     timestamptz not null default now()
);

-- ── RLS Policies ───────────────────────────────────────────────────────────────
-- Enable RLS so anon key only sees what we explicitly allow.

alter table users enable row level security;
alter table signals enable row level security;
alter table agent_verdicts enable row level security;
alter table portfolios enable row level security;
alter table portfolio_verdicts enable row level security;
alter table signal_performance enable row level security;

-- Signals: everyone can read (tier gating happens in application layer)
create policy if not exists "signals_public_read"
  on signals for select using (true);

-- Agent verdicts: everyone can read (Pro gating in app layer)
create policy if not exists "agent_verdicts_public_read"
  on agent_verdicts for select using (true);

-- Signal performance: everyone can read
create policy if not exists "signal_performance_public_read"
  on signal_performance for select using (true);

-- Portfolios: user can only see their own (Clerk user ID must match)
-- Note: using service role key bypasses RLS — fine for backend writes.
create policy if not exists "portfolios_owner_read"
  on portfolios for select using (auth.uid()::text = user_id);

create policy if not exists "portfolio_verdicts_owner_read"
  on portfolio_verdicts for select
  using (portfolio_id in (select id from portfolios where user_id = auth.uid()::text));

-- ── Additive columns on daily_universe_scores ─────────────────────────────────
-- Safe to run on existing DBs — each block only adds the column if absent.
do $$ begin
  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'daily_universe_scores' and column_name = 'sector'
  ) then alter table public.daily_universe_scores add column sector text; end if;
end $$;
do $$ begin
  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'daily_universe_scores' and column_name = 'regime'
  ) then alter table public.daily_universe_scores add column regime text; end if;
end $$;
do $$ begin
  if not exists (
    select 1 from information_schema.columns
    where table_schema = 'public' and table_name = 'daily_universe_scores' and column_name = 'vix'
  ) then alter table public.daily_universe_scores add column vix numeric; end if;
end $$;
