import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";
export const revalidate = 0;

// Read-only: latest price per symbol, written by the worker. Anon key, SELECT only.
export async function GET() {
  const supabaseUrl = process.env.SUPABASE_URL;
  const anonKey = process.env.SUPABASE_ANON_KEY;
  if (!supabaseUrl || !anonKey) {
    return NextResponse.json({ error: "Supabase server environment variables are not configured." }, { status: 500 });
  }
  const endpoint = new URL(supabaseUrl.replace(/\/$/, "") + "/rest/v1/live_prices");
  endpoint.searchParams.set("select", "symbol,ltp,ltp_time");
  endpoint.searchParams.set("limit", "1000");
  const response = await fetch(endpoint, {
    headers: { apikey: anonKey, Authorization: "Bearer " + anonKey },
    cache: "no-store",
  });
  if (!response.ok) {
    return NextResponse.json({ error: "Live price query failed." }, { status: response.status });
  }
  const rows = (await response.json()) as { symbol: string; ltp: number; ltp_time: string }[];
  const prices: Record<string, { ltp: number; time: string }> = {};
  for (const row of rows) prices[row.symbol] = { ltp: Number(row.ltp), time: row.ltp_time };
  return NextResponse.json({ prices }, { headers: { "Cache-Control": "no-store, max-age=0" } });
}
