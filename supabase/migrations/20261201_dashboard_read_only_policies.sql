-- Dashboard (Vercel /api routes) reads with the anon key.
-- Only SELECT is granted; writes stay service-role only (worker).
do $$
declare t text;
begin
  foreach t in array array[
    'scanner_signals','scanner_heartbeat','scanner_market_context',
    'next_day_watchlist','morning_hot_stocks','morning_technical_watch',
    'nse_premarket_study'
  ] loop
    if to_regclass('public.' || t) is not null then
      execute format('alter table public.%I enable row level security', t);
      execute format('drop policy if exists "dashboard_read_%s" on public.%I', t, t);
      execute format('create policy "dashboard_read_%s" on public.%I for select to anon, authenticated using (true)', t, t);
    end if;
  end loop;
end $$;
