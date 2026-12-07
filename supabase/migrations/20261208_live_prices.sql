-- Latest price per symbol (written by the worker every ~10 s), used for LTP and % from entry.
create table if not exists public.live_prices (
  symbol text primary key,
  ltp numeric not null,
  ltp_time timestamptz not null,
  updated_at timestamptz not null default now()
);

alter table public.live_prices enable row level security;
drop policy if exists "dashboard_read_live_prices" on public.live_prices;
create policy "dashboard_read_live_prices" on public.live_prices for select to anon, authenticated using (true);
grant select on public.live_prices to anon, authenticated;
grant select, insert, update on public.live_prices to service_role;

-- pine_signals will also hold Brahmos V9 and Rest-Then-Run rows (next updates).
alter table public.pine_signals drop constraint if exists pine_signals_script_check;
alter table public.pine_signals add constraint pine_signals_script_check
  check (script in ('PXS1', 'MORNING', 'BRAHMOS', 'RT'));
