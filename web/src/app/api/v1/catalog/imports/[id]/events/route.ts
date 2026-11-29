import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string }> }
) {
  const { id } = await context.params;
  const apiBase = process.env.API_INTERNAL_URL || "http://localhost:8000";
  const cookie = req.headers.get("cookie") || "";
  const search = req.nextUrl.search || "";

  const upstream = await fetch(`${apiBase}/api/v1/catalog/imports/${id}/events${search}`, {
    headers: {
      cookie,
      Accept: "text/event-stream",
    },
    cache: "no-store",
  });

  if (!upstream.ok || !upstream.body) {
    return new Response("Unable to connect to import event stream", {
      status: upstream.status || 502,
    });
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    },
  });
}
