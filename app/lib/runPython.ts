import { spawn } from "node:child_process";

export type PythonResult = {
  code: number;
  stdout: string;
  stderr: string;
};

/**
 * Run a Python entrypoint through scripts/run-python.mjs (which picks the right
 * interpreter) and buffer its output. Browser automation must run outside Vercel
 * serverless — this is meant for a Node runtime that can reach the worker.
 */
export function runPython(args: string[]): Promise<PythonResult> {
  return new Promise((resolve, reject) => {
    const child = spawn("node", ["scripts/run-python.mjs", ...args], {
      cwd: process.cwd(),
      env: process.env,
    });

    let stdout = "";
    let stderr = "";

    child.stdout.on("data", (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on("data", (chunk) => {
      stderr += chunk.toString();
    });
    child.on("error", (error) => reject(error));
    child.on("close", (code) => resolve({ code: code ?? 1, stdout, stderr }));
  });
}

export const REQUIRED_ENV_VARS = [
  "LINKEDIN_EMAIL",
  "LINKEDIN_PASSWORD",
  "COOKIES_PATH",
  "DB_PATH",
] as const;

export function missingEnvVars(): string[] {
  return REQUIRED_ENV_VARS.filter((name) => !process.env[name]?.trim());
}
