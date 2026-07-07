import { NextResponse } from "next/server";

import { missingEnvVars, runPython } from "../../lib/runPython";

export const runtime = "nodejs";

type Payload = {
  limit?: number;
  channel?: string;
  subjectTemplate?: string;
};

// POST /api/send — send LinkedIn invites to approved targets via the worker.
export async function POST(request: Request) {
  const missing = missingEnvVars();
  if (missing.length > 0) {
    return NextResponse.json(
      {
        ok: false,
        message: `Missing required environment variable(s): ${missing.join(", ")}. Create a .env file from .env.example and fill in the values.`,
      },
      { status: 400 },
    );
  }

  const payload = (await request.json().catch(() => ({}))) as Payload;
  const limit = Number.isFinite(payload.limit) && Number(payload.limit) > 0 ? Number(payload.limit) : 5;
  const channel = payload.channel === "inmail" ? "inmail" : "invite";
  const subjectTemplate =
    typeof payload.subjectTemplate === "string" ? payload.subjectTemplate.trim() : "";

  if (channel === "inmail" && !subjectTemplate) {
    return NextResponse.json(
      { ok: false, message: "Add a subject before sending Premium messages." },
      { status: 400 },
    );
  }

  try {
    const args = [
      "outreach.py",
      "send",
      "--status",
      "approved",
      "--channel",
      channel,
      "--limit",
      String(limit),
    ];
    if (channel === "inmail") {
      args.push("--subject-template", subjectTemplate);
    }

    const { code, stdout, stderr } = await runPython(args);

    if (code !== 0) {
      return NextResponse.json(
        { ok: false, message: stderr.trim() || stdout.trim() || `send exited with code ${code}.` },
        { status: 500 },
      );
    }

    // The worker logs a "Send complete: {...}" line; surface the tail to the UI.
    const lastLine = stdout.trim().split("\n").filter(Boolean).pop() || "Send complete.";
    return NextResponse.json({ ok: true, message: lastLine });
  } catch (error) {
    return NextResponse.json(
      {
        ok: false,
        message: `Could not start sending: ${error instanceof Error ? error.message : String(error)}`,
      },
      { status: 500 },
    );
  }
}
