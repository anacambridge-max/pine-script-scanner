-- Where the move topped out after each Pine signal (best price in the signal's favour, when, and how long it took).
alter table public.pine_signals
  add column if not exists peak_price numeric,
  add column if not exists peak_time text,          -- HH:MM IST of the candle that made the top
  add column if not exists minutes_to_peak integer; -- minutes after the signal candle closed
