-- What happened after each Pine-port signal (written by the worker, used by the Excel export).
alter table public.pine_signals
  add column if not exists ref_price numeric,
  add column if not exists outcome_status text,      -- OPEN until the 15:10 candle exists, then FINAL
  add column if not exists first_hit text,           -- T1 | SL | AMBIGUOUS | NONE (null when the signal has no SL/T1)
  add column if not exists hit_t2 boolean,
  add column if not exists minutes_to_hit integer,
  add column if not exists ret_15 numeric,           -- % in the signal's favour after 15 / 30 / 60 min and at the close
  add column if not exists ret_30 numeric,
  add column if not exists ret_60 numeric,
  add column if not exists ret_eod numeric,
  add column if not exists mfe_pct numeric,          -- best % move in favour after the signal
  add column if not exists mae_pct numeric;          -- worst % move against after the signal

grant update on public.pine_signals to service_role;
