import { statSync } from "node:fs";

import { NextResponse } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// GET /api/session-status — report whether a saved LinkedIn cookie file exists.
// The dashboard uses this so the "Connected" state reflects reality instead of
// optimistically flipping after the Connect button is pressed. A relative
// COOKIES_PATH resolves against the worker's working directory, as Node does.
export async function GET() {
  const cookiesPath = process.env.COOKIES_PATH?.trim() || "cookies.json";

  let connected = false;
  try {
    connected = statSync(cookiesPath).size > 0;
  } catch {
    connected = false;
  }

  return NextResponse.json({ ok: true, connected });
}
