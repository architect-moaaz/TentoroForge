/**
 * POST /api/documents/pdf — render a PDF on demand.
 * Body: { title?, subtitle?, fields?: [{label,value}], table?: {columns,rows}, footer?, filename? }
 * Returns application/pdf. Forge runtime — do not remove.
 */
import { buildPdf } from "@/lib/pdf";

export const runtime = "nodejs";

export async function POST(req: Request): Promise<Response> {
  // THE APPLICATION'S OWN SAY (`src/lib/app-hooks/access.ts`), for a signed-in
  // person: the PDF is drawn from what the caller sends, so it belongs to no
  // entity; it is asked about as `documents`.
  {
    // A helper that cannot load (an app not yet brought current) lets it through, as the default does.
    const refused = await import("@/lib/app-access").then(async ({ refusedAt, sessionActor }) => {
      const refused = await refusedAt(await sessionActor(), "documents", "read", "documents");
      return refused;
    }, () => null);
    if (refused) return refused;
  }
  try {
    const spec = await req.json();
    const bytes = await buildPdf(spec);
    const name = String(spec.filename || spec.title || "document").replace(/[^\w.-]+/g, "_");
    return new Response(new Uint8Array(bytes), {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `inline; filename="${name}.pdf"`,
      },
    });
  } catch (err) {
    console.error("[api/documents/pdf]", err);
    return Response.json({ error: String(err) }, { status: 500 });
  }
}
