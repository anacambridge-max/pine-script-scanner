-- Signals from the two Pine ports (PxS1 and Morning Movers), written by the worker.
create table if not exists public.pine_signals (
  id bigserial primary key,
  trade_date date not null,
  script text not null check (script in ('PXS1', 'MORNING')),
  symbol text not null,
  kind text not null,
  bar_time timestamptz not null,
  price numeric,
  entry numeric,
  stop_loss numeric,
  target1 numeric,
  target2 numeric,
  note text,
  created_at timestamptz not null default now(),
  unique (trade_date, script, symbol, kind, bar_time)
);

alter table public.pine_signals enable row level security;
drop policy if exists "dashboard_read_pine_signals" on public.pine_signals;
create policy "dashboard_read_pine_signals" on public.pine_signals for select to anon, authenticated using (true);
grant select on public.pine_signals to anon, authenticated;
grant select, insert, update on public.pine_signals to service_role;
