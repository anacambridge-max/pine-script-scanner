-- SIS / SWING rows (script = 'SIS'): SIS BUY/SELL, SWING BUY/SELL, SIS PICK BUY/SELL.
alter table public.pine_signals drop constraint if exists pine_signals_script_check;
alter table public.pine_signals add constraint pine_signals_script_check
  check (script in ('PXS1', 'MORNING', 'BRAHMOS', 'RT', 'SIS'));
