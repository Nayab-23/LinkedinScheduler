import { spawn } from "node:child_process";
import { NextResponse } from "next/server";

export const runtime = "nodejs";

type Payload = {
  companies?: string[];
  maxPages?: number;
  messageTemplate?: string;
};

export async function POST(request: Request) {
  const payload = (await request.json().catch(() => ({}))) as Payload;
  const companies = (payload.companies || []).map((company) => company.trim()).filter(Boolean);
  const maxPages = Number.isFinite(payload.maxPages) ? Number(payload.maxPages) : 1;
  const messageTemplate = typeof payload.messageTemplate === "string" ? payload.messageTemplate.trim() : "";

  if (companies.length === 0) {
    return NextResponse.json(
      { ok: false, message: "Add at least one company before discovery." },
      { status: 400 },
    );
  }

  return new Promise<Response>((resolve) => {
    const runner = ["scripts", "run-python.mjs"].join("/");
    const args = [
      runner,
      ["outreach.py"].join(""),
      ["discover"].join(""),
      "--companies",
      companies.join(","),
      "--max-pages",
      String(maxPages),
    ];
    if (messageTemplate) {
      args.push("--message-template", messageTemplate);
    }

    const child = spawn(
      "node",
      args,
      {
        cwd: process.cwd(),
        env: process.env,
      },
    );

    let stdout = "";
    let stderr = "";

    child.stdout.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
    });

    child.on("error", (error) => {
      resolve(
        NextResponse.json(
          {
            ok: false,
            message: `Could not start prospect discovery: ${error.message}`,
          },
          { status: 500 },
        ),
      );
    });

    child.on("close", (code) => {
      if (code === 0) {
        resolve(
          NextResponse.json({
            ok: true,
            message: stdout.trim() || "Discovery completed.",
          }),
        );
        return;
      }

      resolve(
        NextResponse.json(
          {
            ok: false,
            message: stderr.trim() || stdout.trim() || `outreach.py exited with code ${code}.`,
          },
          { status: 500 },
        ),
      );
    });
  });
}
