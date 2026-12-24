import { NextRequest, NextResponse } from "next/server";

// A page on another site can point its own name at 127.0.0.1 and read the API through this server.
// Only requests addressed to this machine by a local name are answered.
const LOCAL = new Set(["127.0.0.1", "localhost", "[::1]"]);

export function proxy(request: NextRequest) {
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "").toLowerCase();
  return LOCAL.has(host) ? NextResponse.next() : new NextResponse("refused", { status: 403 });
}
