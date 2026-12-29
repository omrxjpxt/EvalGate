import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const outDir = path.join(root, ".test-dist");
const tscBin = path.join(root, "node_modules", ".bin", "tsc");
const aliasLoader = path.join(root, "scripts", "test-alias.cjs");

try {
  fs.rmSync(outDir, { recursive: true, force: true });

  const compile = spawnSync(tscBin, ["-p", "tsconfig.test.json"], {
    cwd: root,
    stdio: "inherit",
  });
  if (compile.status !== 0) {
    process.exit(compile.status ?? 1);
  }

  const testDir = path.join(outDir, "lib", "__tests__");
  const testFiles = fs
    .readdirSync(testDir)
    .filter((f) => f.endsWith(".test.js"))
    .sort()
    .map((f) => path.join(testDir, f));

  if (testFiles.length === 0) {
    console.error("No compiled test files found.");
    process.exit(1);
  }

  const run = spawnSync(
    process.execPath,
    ["--require", aliasLoader, "--test", ...testFiles],
    {
      cwd: root,
      stdio: "inherit",
    }
  );
  process.exit(run.status ?? 1);
} finally {
  fs.rmSync(outDir, { recursive: true, force: true });
}
