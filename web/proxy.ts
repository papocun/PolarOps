import { NextRequest, NextResponse } from "next/server";
import snapshot from "./lib/hosted-demo.json";

// A page on another site can point its own name at 127.0.0.1 and read the API through this server.
// Only requests addressed to this machine by a local name are answered.
const LOCAL = new Set(["127.0.0.1", "localhost", "[::1]"]);

export function proxy(request: NextRequest) {
  if (process.env.VERCEL === "1") {
    if (process.env.POLAROPS_API_ORIGIN) return NextResponse.next();
    const path = request.nextUrl.pathname;
    if (!path.startsWith("/api/")) return NextResponse.next();
    if (request.method !== "GET") {
      return NextResponse.json({ detail: "This hosted demo is read-only. Run PolarOps locally for Dispatch and changes." }, { status: 405 });
    }
    const key = path.slice(4);
    return Object.hasOwn(snapshot, key)
      ? NextResponse.json(snapshot[key as keyof typeof snapshot])
      : NextResponse.json({ detail: "Unavailable in the hosted demo." }, { status: 404 });
  }
  const host = (request.headers.get("host") ?? "").replace(/:\d+$/, "").toLowerCase();
  return LOCAL.has(host) ? NextResponse.next() : new NextResponse("refused", { status: 403 });
}
