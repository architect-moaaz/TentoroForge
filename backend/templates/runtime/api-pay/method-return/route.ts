/**
 * GET /api/pay/method-return?method=<id> — where a gateway sends a payer back
 * after saving a card (Stripe Checkout in setup mode). The gateway is asked
 * what became of it, and the payer is sent on to the page the process named,
 * as the saved card's row holds it (never an address from the request), with
 * `method=<id>&status=<active|failed|pending>`. Nothing here trusts the
 * request. Forge runtime — do not remove.
 */
import { NextResponse } from "next/server";
import { initializeRuntime } from "@/lib/runtime-loader";

export const runtime = "nodejs";

export async function GET(req: Request) {
  await initializeRuntime();
  const url = new URL(req.url);
  const id = String(url.searchParams.get("method") ?? "");
  const cancelled = url.searchParams.get("cancelled") === "1";
  const methods = await import("@/lib/payments/methods");
  const row = id ? await methods.methodGet(id) : null;
  if (!row) return NextResponse.json({ error: "no such saved card" }, { status: 404 });
  // Asked either way: a card saved in another tab is saved.
  const out = await methods.confirmMethod(row.id, { cancelled });
  const status = out.row?.status ?? row.status;
  const target = status === "active" ? row.success_url : row.cancel_url ?? row.success_url;
  if (!target) return NextResponse.json({ status });
  const dest = new URL(target);
  dest.searchParams.set("method", row.id);
  dest.searchParams.set("status", status);
  if (cancelled) dest.searchParams.set("cancelled", "1");
  return NextResponse.redirect(dest.toString(), 303);
}
