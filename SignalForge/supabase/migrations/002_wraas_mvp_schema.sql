create extension if not exists pgcrypto;

create table if not exists public.companies (
    id uuid primary key default gen_random_uuid(),
    ticker varchar(12) not null unique,
    name text not null default '',
    sector text,
    industry text,
    market_cap numeric,
    is_in_universe boolean not null default true,
    cik text,
    created_at timestamptz not null default timezone('utc'::text, now()),
    updated_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.daily_universe_scores (
    eval_date date not null,
    ticker varchar(12) not null,
    predicted_sharpe numeric(8, 5) not null,
    percentile_rank numeric(5, 4) not null,
    trend_passed boolean not null,
    veto_passed boolean not null,
    veto_reason text,
    shap_drivers jsonb not null default '{"positive":[],"negative":[]}'::jsonb,
    sector text,
    regime text,
    vix numeric,
    created_at timestamptz not null default timezone('utc'::text, now()),
    primary key (eval_date, ticker)
);

create table if not exists public.portfolio_holdings (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    ticker varchar(12) not null,
    shares numeric(16, 6) not null,
    cost_basis_per_share numeric(12, 4) not null,
    inserted_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.ingest_queue (
    id uuid primary key default gen_random_uuid(),
    job_type text not null check (job_type in ('earnings_call', 'sec_filing', 'analyst_events', 'macro', 'insider')),
    source_id uuid,
    payload jsonb,
    priority integer not null default 5,
    attempts integer not null default 0,
    max_attempts integer not null default 3,
    locked_at timestamptz,
    locked_by text,
    process_after timestamptz not null default timezone('utc'::text, now()),
    error_message text,
    created_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.sec_filings (
    id uuid primary key default gen_random_uuid(),
    company_id uuid references public.companies(id) on delete set null,
    ticker varchar(12),
    cik text not null,
    filing_type text not null,
    filing_date date not null,
    period_of_report date,
    accession_number text not null unique,
    doc_url text,
    full_text text,
    ingest_status text not null default 'pending',
    ingested_at timestamptz,
    error_message text,
    created_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.analyst_events (
    id uuid primary key default gen_random_uuid(),
    ticker varchar(12) not null,
    company_id uuid references public.companies(id) on delete set null,
    analyst_firm text not null,
    analyst_name text,
    event_type text not null,
    rating_from text,
    rating_to text,
    target_from numeric,
    target_to numeric,
    event_date date not null,
    source text,
    raw_data jsonb,
    created_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.insider_transactions (
    id uuid primary key default gen_random_uuid(),
    ticker varchar(12) not null,
    company_id uuid references public.companies(id) on delete set null,
    insider_name text not null default '',
    insider_title text,
    transaction_type text not null default 'buy',
    shares numeric,
    price_per_share numeric,
    total_value numeric,
    transaction_date date not null default current_date,
    form4_url text,
    accession_number text unique,
    source text not null default 'sec',
    created_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.macro_sources (
    id uuid primary key default gen_random_uuid(),
    source_type text not null,
    title text not null,
    published_date date not null,
    doc_url text unique,
    full_text text,
    ingest_status text not null default 'pending',
    ingested_at timestamptz,
    error_message text,
    created_at timestamptz not null default timezone('utc'::text, now())
);

create table if not exists public.earnings_calls (
    id uuid primary key default gen_random_uuid(),
    company_id uuid references public.companies(id) on delete set null,
    ticker varchar(12) not null,
    fiscal_quarter text not null,
    fiscal_year integer not null,
    call_date date,
    transcript_raw text,
    transcript_source text,
    audio_url text,
    ingest_status text not null default 'pending',
    ingested_at timestamptz,
    error_message text,
    created_at timestamptz not null default timezone('utc'::text, now())
);

create index if not exists idx_universe_lookup on public.daily_universe_scores(eval_date, ticker);
create index if not exists idx_user_holdings on public.portfolio_holdings(user_id);
create index if not exists idx_ingest_due on public.ingest_queue(priority, process_after) where locked_at is null;
create index if not exists idx_companies_universe on public.companies(is_in_universe, ticker);

alter table public.daily_universe_scores enable row level security;
alter table public.portfolio_holdings enable row level security;
alter table public.companies enable row level security;

drop policy if exists "Public read universe scores" on public.daily_universe_scores;
create policy "Public read universe scores"
on public.daily_universe_scores for select
using (true);

drop policy if exists "Public read companies" on public.companies;
create policy "Public read companies"
on public.companies for select
using (true);

drop policy if exists "Users own portfolio holdings" on public.portfolio_holdings;
create policy "Users own portfolio holdings"
on public.portfolio_holdings for all
using (auth.uid() = user_id)
with check (auth.uid() = user_id);
