import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";

const [,, scriptName, ...args] = process.argv;

if (!scriptName) {
  console.error("Missing script name.");
  process.exit(1);
}

const cwd = process.cwd();
const candidates = [join(cwd, ".venv/bin/python"), join(cwd, ".venv/Scripts/python.exe"), "python3"];
const pythonBin = candidates.find((candidate) => candidate === "python3" || existsSync(candidate)) || "python3";

const child = spawn(pythonBin, [scriptName, ...args], {
  cwd,
  env: process.env,
  stdio: "inherit",
});

child.on("exit", (code) => {
  process.exit(code ?? 1);
});

child.on("error", (error) => {
  console.error(error.message);
  process.exit(1);
});
