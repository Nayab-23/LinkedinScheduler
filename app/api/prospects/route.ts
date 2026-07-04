import { NextResponse } from "next/server";

import { runPython } from "../../lib/runPython";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const ALLOWED_STATUSES = new Set([
  "pending",
  "approved",
  "rejected",
  "sent",
  "failed",
  "skipped",
]);

// GET /api/prospects — return every outreach target from the worker's database.
export async function GET() {
  try {
    const { code, stdout, stderr } = await runPython(["outreach.py", "export"]);
    if (code !== 0) {
      return NextResponse.json(
        { ok: false, message: stderr.trim() || `export exited with code ${code}.` },
        { status: 500 },
      );
    }

    let prospects: unknown;
    try {
      prospects = JSON.parse(stdout.trim() || "[]");
    } catch {
      return NextResponse.json(
        { ok: false, message: "Could not parse prospect data from the worker." },
        { status: 500 },
      );
    }

    return NextResponse.json({ ok: true, prospects });
  } catch (error) {
    return NextResponse.json(
      {
        ok: false,
        message: `Could not load prospects: ${error instanceof Error ? error.message : String(error)}`,
      },
      { status: 500 },
    );
  }
}

// PATCH /api/prospects — update a single target's status (approve/reject/etc.).
export async function PATCH(request: Request) {
  const payload = (await request.json().catch(() => ({}))) as {
    id?: number;
    status?: string;
  };
  const id = Number(payload.id);
  const status = String(payload.status || "");

  if (!Number.isInteger(id) || id <= 0) {
    return NextResponse.json({ ok: false, message: "A valid prospect id is required." }, { status: 400 });
  }
  if (!ALLOWED_STATUSES.has(status)) {
    return NextResponse.json({ ok: false, message: `Unsupported status '${status}'.` }, { status: 400 });
  }

  try {
    const { code, stderr } = await runPython([
      "outreach.py",
      "set-status",
      "--id",
      String(id),
      "--status",
      status,
    ]);
    if (code !== 0) {
      return NextResponse.json(
        { ok: false, message: stderr.trim() || `set-status exited with code ${code}.` },
        { status: 500 },
      );
    }
    return NextResponse.json({ ok: true });
  } catch (error) {
    return NextResponse.json(
      {
        ok: false,
        message: `Could not update prospect: ${error instanceof Error ? error.message : String(error)}`,
      },
      { status: 500 },
    );
  }
}
