/** The extension's package.json, grammar, and bundled files hang together. */
import * as assert from "node:assert/strict";
import * as fs from "fs";
import * as path from "path";
import { test } from "node:test";
import { STUDIO, makeCli } from "./support";

const manifest = JSON.parse(fs.readFileSync(path.join(STUDIO, "package.json"), "utf8"));
const grammar = JSON.parse(fs.readFileSync(path.join(STUDIO, "syntaxes", "poly.tmLanguage.json"), "utf8"));
const source = fs.readFileSync(path.join(STUDIO, "src", "extension.ts"), "utf8");

test("every contributed command is implemented and titled", () => {
  for (const command of manifest.contributes.commands) {
    assert.ok(command.title && command.category === "Omnic", command.command);
    assert.ok(source.includes(`"${command.command}"`), `${command.command} is not registered`);
  }
});

test("run, stop, and inspect have keyboard shortcuts", () => {
  const bound = manifest.contributes.keybindings.map((binding: { command: string }) => binding.command);
  assert.deepEqual(bound.sort(), ["omnic.inspect", "omnic.run", "omnic.stop"]);
  for (const binding of manifest.contributes.keybindings) {
    assert.ok(binding.key && binding.mac && binding.when);
  }
});

test("theme colours used in code are contributed with light, dark, and high-contrast values", () => {
  const contributed = new Map<string, Record<string, string>>(
    manifest.contributes.colors.map((color: { id: string; defaults: Record<string, string> }) => [color.id, color.defaults])
  );
  const used = [...source.matchAll(/"(omnic\.[a-zA-Z]+Block)"/g)].map((match) => match[1]);
  assert.ok(used.length >= 5);
  for (const id of used) {
    const defaults = contributed.get(id);
    assert.ok(defaults, `${id} is not contributed`);
    for (const theme of ["dark", "light", "highContrast", "highContrastLight"]) {
      assert.ok(defaults[theme], `${id} has no ${theme} colour`);
    }
  }
});

test("settings read in code are declared", () => {
  const declared = Object.keys(manifest.contributes.configuration.properties);
  const read = [...source.matchAll(/\.get<[^>]+>\("([a-zA-Z.]+)"/g)].map((match) => `omnic.${match[1]}`);
  assert.ok(read.length >= 5);
  for (const name of read) {
    assert.ok(declared.includes(name), `${name} is not declared`);
  }
});

test("running is limited in untrusted workspaces", () => {
  const trust = manifest.capabilities.untrustedWorkspaces;
  assert.equal(trust.supported, "limited");
  assert.ok(trust.restrictedConfigurations.includes("omnic.command"));
  assert.ok(source.includes("vscode.workspace.isTrusted"));
});

test("the extension does not activate on startup and bundles no runtime dependencies", () => {
  assert.deepEqual(manifest.activationEvents, []);
  assert.equal(manifest.dependencies, undefined);
});

test("grammar embeds real Python and JavaScript grammars under headers", () => {
  assert.equal(grammar.scopeName, "source.poly");
  assert.equal(manifest.contributes.grammars[0].scopeName, "source.poly");
  assert.deepEqual(manifest.contributes.grammars[0].embeddedLanguages, {
    "meta.embedded.block.python": "python",
    "meta.embedded.block.javascript": "javascript",
    "meta.embedded.block.c": "c",
    "meta.embedded.block.html": "html",
    "meta.embedded.block.css": "css",
  });
  assert.equal(grammar.repository["html-region"].patterns[0].include, "text.html.basic");
  assert.equal(grammar.repository["css-region"].patterns[0].include, "source.css");
  assert.equal(grammar.repository["c-region"].patterns[0].include, "source.c");
  assert.equal(grammar.repository["python-region"].patterns[0].include, "source.python");
  assert.equal(grammar.repository["javascript-region"].patterns[0].include, "source.js");
});

test("grammar header and tag names match the runner's languages and aliases", async () => {
  const report = await makeCli().doctor();
  for (const language of report.languages) {
    const region = grammar.repository[`${language.name}-region`];
    assert.ok(region, `no grammar region for ${language.name}`);
    for (const name of [language.name, ...language.aliases]) {
      assert.ok(new RegExp(`[:|]${name}[|)]`).test(region.begin), `${name} missing from the ${language.name} header rule`);
      const inTagRule = new RegExp(`[:|]${name}[|)]`).test(grammar.repository["language-tag"].match);
      // Only languages with an inline tag appear in the tag rule.
      assert.equal(inTagRule, language.tag !== null, `${name} and the tag rule disagree`);
    }
  }
});

test("bundled files exist and the package excludes sources and tests", () => {
  for (const file of ["media/setup.md", "language-configuration.json", "snippets/poly.json", "README.md", "CHANGELOG.md", "LICENSE"]) {
    assert.ok(fs.existsSync(path.join(STUDIO, file)), `${file} is missing`);
  }
  const ignore = fs.readFileSync(path.join(STUDIO, ".vscodeignore"), "utf8");
  for (const pattern of ["src/**", "out/test/**", "node_modules/**", "scripts/**", "**/__pycache__/**"]) {
    assert.ok(ignore.includes(pattern), `.vscodeignore should exclude ${pattern}`);
  }
  assert.ok(!/^runner/m.test(ignore), "the bundled runner must ship in the package");
});

test("packaging bundles the runner before building the .vsix", () => {
  assert.match(manifest.scripts.package, /bundle-runner.*vsce package/);
  assert.match(manifest.scripts["test:vscode"], /bundle-runner/);
  assert.ok(fs.existsSync(path.join(STUDIO, "scripts", "bundle-runner.js")));
});

test("the setup guide states what runs and when", () => {
  const guide = fs.readFileSync(path.join(STUDIO, "media", "setup.md"), "utf8");
  assert.match(guide, /never executes/);
  assert.match(guide, /not a security sandbox/);
});
