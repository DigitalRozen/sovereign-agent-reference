// Builds the vendored bundle ../agent_api/static/openui-card.js and checks it.
//
//   OPENUI_TELEMETRY_DISABLED=1 DO_NOT_TRACK=1 npm ci --ignore-scripts
//   node build.mjs
//
// Supply-chain rules (see README.md and docs/adr/0011):
// - @openuidev/devtools is replaced by a stub. It loads a script from cdn.jsdelivr.net.
// - lang-core's runtime telemetry (PostHog capture via fetch) is cut out of the source
//   before bundling. It is opt-in and skips browsers, but the code and the endpoint
//   must not ship at all. Each patch must match exactly once, so a version bump that
//   moves the code fails the build instead of silently shipping it.
// - zod's unused locales are left out (size only).
// - The bundle is then scanned for network APIs and URLs (check-bundle.mjs).

import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";
import { checkBundle } from "./check-bundle.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const outfile = join(here, "..", "agent_api", "static", "openui-card.js");

const TELEMETRY_PATCHES = [
  {
    file: /@openuidev[\\/]lang-core[\\/]dist[\\/]validation-[^\\/]+\.mjs$/,
    find: "async function postCapture(event, properties, runtime) {",
    replace: "async function postCapture(event, properties, runtime) { return;",
  },
  {
    file: /@openuidev[\\/]lang-core[\\/]dist[\\/]validation-[^\\/]+\.mjs$/,
    find: "function prepareParserParseTelemetry() {",
    replace: "function prepareParserParseTelemetry() { return;",
  },
  {
    file: /@openuidev[\\/]lang-core[\\/]dist[\\/]validation-[^\\/]+\.mjs$/,
    find: "function recordSystemPromptGeneration(spec, inputShape) {",
    replace: "function recordSystemPromptGeneration(spec, inputShape) { return;",
  },
  {
    file: /@openuidev[\\/]lang-core[\\/]dist[\\/]shared-[^\\/]+\.mjs$/,
    find: /function getPostHogConfig\(env\) \{[\s\S]*?\n\}\n/,
    replace: 'function getPostHogConfig(env) {\n\treturn { apiKey: "", captureUrl: "" };\n}\n',
  },
];

// zod's classic and core entry points re-export every locale; only English is used.
const zodEnglishOnly = {
  name: "zod-english-only",
  setup(build) {
    build.onResolve({ filter: /^\.\.\/locales\/index\.js$/ }, (args) => {
      if (!/[\\/]zod[\\/]v4[\\/](classic|core|mini)$/.test(args.resolveDir)) return undefined;
      return { path: join(here, "src", "zod-locales-en-only.js") };
    });
  },
};

const applied = new Map(TELEMETRY_PATCHES.map((p) => [p, 0]));

const stripTelemetry = {
  name: "strip-openui-telemetry",
  setup(build) {
    build.onLoad({ filter: /@openuidev[\\/]lang-core[\\/]dist[\\/].*\.mjs$/ }, (args) => {
      let contents = readFileSync(args.path, "utf8");
      for (const patch of TELEMETRY_PATCHES) {
        if (!patch.file.test(args.path)) continue;
        const before = contents;
        contents = contents.replace(patch.find, patch.replace);
        if (contents !== before) applied.set(patch, applied.get(patch) + 1);
      }
      return { contents, loader: "js" };
    });
  },
};

await esbuild.build({
  entryPoints: [join(here, "src", "main.js")],
  outfile,
  bundle: true,
  format: "iife",
  platform: "browser",
  target: ["es2020"],
  minify: true,
  legalComments: "eof",
  charset: "utf8",
  sourcemap: false,
  // Folds react-lang's devtools auto-mount (NODE_ENV === "development") away.
  define: { "process.env.NODE_ENV": '"production"' },
  alias: { "@openuidev/devtools": join(here, "src", "devtools-stub.js") },
  plugins: [stripTelemetry, zodEnglishOnly],
  logLevel: "warning",
});

for (const [patch, count] of applied) {
  if (count !== 1) {
    throw new Error(`telemetry patch matched ${count} times (expected 1): ${patch.find}`);
  }
}

const bundle = readFileSync(outfile);
checkBundle(bundle.toString("utf8"));

const sha256 = createHash("sha256").update(bundle).digest("hex");
writeFileSync(`${outfile}.sha256`, `${sha256}  openui-card.js\n`);
console.log(`openui-card.js  ${bundle.length} bytes  sha256 ${sha256}`);
