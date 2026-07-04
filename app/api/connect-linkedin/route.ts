import { spawn } from "node:child_process";
import { NextResponse } from "next/server";

export const runtime = "nodejs";

function missingEnvVars() {
  return ["LINKEDIN_EMAIL", "LINKEDIN_PASSWORD", "COOKIES_PATH", "DB_PATH"].filter(
    (name) => !process.env[name]?.trim(),
  );
}

export async function POST() {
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

  return new Promise<Response>((resolve) => {
    const runner = ["scripts", "run-python.mjs"].join("/");
    const child = spawn("node", [runner, ["save_session.py"].join("")], {
      cwd: process.cwd(),
      env: process.env,
    });

    child.stdout.on("data", (chunk) => {
      process.stdout.write(chunk);
    });

    let stderr = "";

    child.stderr.on("data", (chunk) => {
      process.stderr.write(chunk);
      stderr += chunk.toString();
    });

    child.on("error", (error) => {
      resolve(
        NextResponse.json(
          {
            ok: false,
            message: `Could not start LinkedIn session capture: ${error.message}`,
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
            message: "LinkedIn login started. Complete the browser session and save cookies.",
          }),
        );
        return;
      }

      resolve(
        NextResponse.json(
          {
            ok: false,
            message: stderr.trim() || `save_session.py exited with code ${code}.`,
          },
          { status: 500 },
        ),
      );
    });
  });
}
