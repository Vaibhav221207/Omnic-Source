/**
 * Shared setup for the extension's tests.
 *
 * The tests talk to the real `omnic` command from this repository
 * (`python -m omnic` with PYTHONPATH pointing at ../src), so they check the
 * actual interface between the extension and the runner, not a copy of it.
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { OmnicCli } from "../cli";

/** The repository root (studio/out/test -> three levels up). */
export const REPO = path.resolve(__dirname, "..", "..", "..");
export const STUDIO = path.join(REPO, "studio");
export const EXAMPLES = path.join(REPO, "examples");
export const PYTHON = process.env.OMNIC_TEST_PYTHON || "python";

export function testEnv(extra: NodeJS.ProcessEnv = {}): NodeJS.ProcessEnv {
  return { ...process.env, PYTHONPATH: path.join(REPO, "src"), ...extra };
}

export function makeCli(extraEnv: NodeJS.ProcessEnv = {}): OmnicCli {
  return new OmnicCli(() => ({ configured: `${PYTHON} -m omnic`, env: testEnv(extraEnv) }));
}

export function tempFolder(): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), "omnic-studio-test-"));
}

export function writeProgram(folder: string, name: string, text: string): string {
  const file = path.join(folder, name);
  fs.writeFileSync(file, text, "utf8");
  return file;
}
