import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";
export const revalidate = 0;

const columns = [
  "id", "script", "symbol", "kind", "bar_time", "price",
  "entry", "stop_loss", "target1", "target2", "note", "first_hit",
].join(",");

// Read-only: the dashboard uses the anon key. RLS allows SELECT only.
export async function GET() {
  const supabaseUrl = process.env.SUPABASE_URL;
  const anonKey = process.env.SUPABASE_ANON_KEY;
  if (!supabaseUrl || !anonKey) {
    return NextResponse.json({ error: "Supabase server environment variables are not configured." }, { status: 500 });
  }

  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
  const endpoint = new URL(supabaseUrl.replace(/\/$/, "") + "/rest/v1/pine_signals");
  endpoint.searchParams.set("select", columns);
  endpoint.searchParams.set("trade_date", `eq.${today}`);
  endpoint.searchParams.set("order", "bar_time.desc");
  endpoint.searchParams.set("limit", "1000");

  const response = await fetch(endpoint, {
    headers: { apikey: anonKey, Authorization: "Bearer " + anonKey },
    cache: "no-store",
  });
  const body = await response.text();
  if (!response.ok) {
    return NextResponse.json({ error: "Pine signal query failed." }, { status: response.status });
  }
  return NextResponse.json({ signals: JSON.parse(body) }, { headers: { "Cache-Control": "no-store, max-age=0" } });
}
