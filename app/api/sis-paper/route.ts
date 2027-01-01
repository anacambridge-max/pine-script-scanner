import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Paper trades of SIS PEHLI PASAND and of the TOP BUY / TOP SELL cards. The backtest ended on 2026-12-29, so counting starts the next day.
const START = "2026-12-30";
const columns = "id,trade_date,script,symbol,kind,bar_time,price,entry,stop_loss,target1,target2,note,outcome_status";

export async function GET() {
  const base = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_ANON_KEY;
  if (!base || !key) return NextResponse.json({ error: "Supabase server environment variables are not configured." }, { status: 500 });
  const url = new URL(base.replace(/\/$/, "") + "/rest/v1/pine_signals");
  url.searchParams.set("select", columns);
  url.searchParams.set("script", "eq.SIS");
  url.searchParams.set("kind", 'in.("SIS PICK BUY","SIS PICK SELL","TOP BUY","TOP SELL","PAKKA BUY","PAKKA SELL","TOP3 SELL")');
  url.searchParams.set("trade_date", `gte.${START}`);
  url.searchParams.set("order", "bar_time.desc");
  url.searchParams.set("limit", "1000");
  try {
    const response = await fetch(url, { headers: { apikey: key, Authorization: "Bearer " + key }, cache: "no-store", signal: AbortSignal.timeout(8000) });
    if (!response.ok) return NextResponse.json({ error: "Paper trade query failed." }, { status: response.status });
    return NextResponse.json({ rows: await response.json() }, { headers: { "Cache-Control": "no-store, max-age=0" } });
  } catch {
    return NextResponse.json({ error: "Paper trades are temporarily unavailable." }, { status: 503 });
  }
}
