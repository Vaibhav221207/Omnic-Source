/**
 * Runs suite.ts inside the VS Code that is installed on this machine.
 *
 * Nothing is downloaded. A separate, temporary profile and extensions folder
 * are used, so your own VS Code settings and extensions are not touched. A
 * VS Code window opens for a few seconds while the checks run.
 *
 * Usage: npm run test:vscode
 * Set OMNIC_VSCODE_EXE to the VS Code program if it is not found.
 */
import { spawn, spawnSync } from "child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { EXAMPLES, PYTHON, STUDIO } from "../support";

function findCode(): string | undefined {
  if (process.env.OMNIC_VSCODE_EXE) {
    return process.env.OMNIC_VSCODE_EXE;
  }
  if (process.platform !== "win32") {
    return undefined;
  }
  const where = spawnSync("where", ["code"], { encoding: "utf8" });
  for (const line of (where.stdout ?? "").split(/\r?\n/)) {
    const candidate = path.join(path.dirname(line.trim()), "..", "Code.exe");
    if (line.trim() && fs.existsSync(candidate)) {
      return path.resolve(candidate);
    }
  }
  return undefined;
}

function main(): void {
  const code = findCode();
  if (!code) {
    console.log("SKIPPED: VS Code was not found. Set OMNIC_VSCODE_EXE to run these checks.");
    return;
  }
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "omnic-studio-vscode-"));
  const workspace = path.join(temp, "workspace");
  fs.mkdirSync(path.join(workspace, ".vscode"), { recursive: true });
  for (const name of ["hello.poly", "headerless.poly", "needs-a-tag.poly", "error-line.poly", "c-stats.poly"]) {
    fs.copyFileSync(path.join(EXAMPLES, name), path.join(workspace, name));
  }
  fs.writeFileSync(
    path.join(workspace, "loop.poly"),
    '[python]\nprint("looping", flush=True)\nwhile True:\n    pass\n',
    "utf8"
  );
  const marker = path.join(workspace, "marker.txt");
  fs.writeFileSync(
    path.join(workspace, "side-effect.poly"),
    `[python]\nopen(${JSON.stringify(marker)}, "w").write("ran")\n`,
    "utf8"
  );
  // No omnic.command and no PYTHONPATH: the extension must work with only its
  // bundled runner and the Python on this machine, as it does for a new user.
  fs.writeFileSync(
    path.join(workspace, ".vscode", "settings.json"),
    JSON.stringify(PYTHON === "python" ? {} : { "omnic.python": PYTHON }, null, 2),
    "utf8"
  );
  if (!fs.existsSync(path.join(STUDIO, "runner", "run_omnic.py"))) {
    console.error("The runner is not bundled. Run `npm run bundle-runner` first.");
    process.exit(1);
  }
  const resultFile = path.join(temp, "result.json");
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    OMNIC_STUDIO_TEST_RESULT: resultFile,
  };
  delete env.PYTHONPATH;
  delete env.ELECTRON_RUN_AS_NODE;

  const child = spawn(
    code,
    [
      workspace,
      `--extensionDevelopmentPath=${STUDIO}`,
      `--extensionTestsPath=${path.join(__dirname, "suite.js")}`,
      `--user-data-dir=${path.join(temp, "user")}`,
      `--extensions-dir=${path.join(temp, "extensions")}`,
      "--disable-workspace-trust",
      "--skip-welcome",
      "--skip-release-notes",
      "--disable-updates",
      "--new-window",
    ],
    { env, stdio: ["ignore", "pipe", "pipe"] }
  );
  // Keep VS Code's own messages; they explain a failure before the checks start.
  let log = "";
  child.stdout?.on("data", (chunk) => (log += chunk));
  child.stderr?.on("data", (chunk) => (log += chunk));
  const timer = setTimeout(() => {
    console.error("VS Code did not finish within 4 minutes; stopping it.");
    child.kill();
  }, 240000);
  child.on("close", (exitCode) => {
    clearTimeout(timer);
    let ok = exitCode === 0;
    if (fs.existsSync(resultFile)) {
      const result = JSON.parse(fs.readFileSync(resultFile, "utf8"));
      for (const name of result.passed) {
        console.log(`  ok    ${name}`);
      }
      for (const item of result.failed) {
        console.log(`  FAIL  ${item.name}\n        ${String(item.error).split("\n").join("\n        ")}`);
      }
      console.log(`${result.passed.length} passed, ${result.failed.length} failed (VS Code exit code ${exitCode})`);
      ok = ok && result.failed.length === 0;
    } else {
      console.log(`No result file was written (VS Code exit code ${exitCode}).`);
      console.log("Last messages from VS Code:\n" + log.split(/\r?\n/).slice(-40).join("\n"));
      ok = false;
    }
    try {
      fs.rmSync(temp, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 });
    } catch {
      // VS Code can keep files locked for a moment; the folder is in the temp directory.
    }
    process.exit(ok ? 0 : 1);
  });
}

main();
