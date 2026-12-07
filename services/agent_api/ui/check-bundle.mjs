// Fails if the built bundle contains telemetry, network APIs, dynamic code or
// unexpected URLs. Run by build.mjs, and on its own:
//   node check-bundle.mjs ../agent_api/static/openui-card.js

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

// Words and APIs that must not appear at all.
const FORBIDDEN = [
  /posthog/i,
  /telemetry/i,
  /cloudfront/i,
  /jsdelivr/i,
  /phc_[A-Za-z0-9]/,
  /\bfetch\s*\(/,
  /XMLHttpRequest/,
  /sendBeacon/,
  /\bWebSocket\b/,
  /\bEventSource\b/,
  /\bimportScripts\b/,
  /\bimport\s*\(/,
  /\beval\s*\(/,
  /new Function\s*\(/,
];
// react-dom itself contains the code that handles dangerouslySetInnerHTML, so that rule
// is checked on our own sources instead (test/card.test.mjs).

// URLs that may appear: they only occur inside error-message and license strings
// and are never requested. Anything else fails the check.
const ALLOWED_URL_PREFIXES = [
  "https://react.dev/errors/",
  "https://react.dev/link/",
  "https://www.openui.com/docs/",
  "https://zod.dev/",
  "http://www.w3.org/", // XML namespace names in react-dom (svg, xlink)
  "https://json-schema.org/", // $schema identifiers in zod's JSON Schema code
  "http://json-schema.org/",
  "https://example.com", // example text in lang-core's prompt generator, never called here
  "http://[${", // zod's IPv6 check parses `http://[${value}]` with new URL(), no request
];

export function checkBundle(source) {
  const problems = [];
  for (const pattern of FORBIDDEN) {
    const match = source.match(pattern);
    if (match) problems.push(`forbidden ${pattern}: ...${context(source, match.index)}...`);
  }
  for (const match of source.matchAll(/https?:\/\/[^\s"'`)<>\\]+/g)) {
    if (!ALLOWED_URL_PREFIXES.some((prefix) => match[0].startsWith(prefix))) {
      problems.push(`unexpected URL ${match[0]}`);
    }
  }
  if (problems.length) {
    throw new Error(`bundle check failed:\n  ${problems.join("\n  ")}`);
  }
  return true;
}

function context(source, index) {
  return source.slice(Math.max(0, index - 40), index + 60).replace(/\s+/g, " ");
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const file = process.argv[2] ?? new URL("../agent_api/static/openui-card.js", import.meta.url);
  checkBundle(readFileSync(file, "utf8"));
  console.log("bundle check passed: no telemetry, network APIs, dynamic code or unexpected URLs");
}
