# OpenUI card bundle

This directory builds `../agent_api/static/openui-card.js` and generates `../agent_api/card_prompt.txt` from the same component library. The run page uses it to draw the model's draft card. The built bundle is committed, so the Docker image, `uv run` and `make test` need no Node. The card is display only ([ADR-0011](../../../docs/adr/0011-model-generated-ui-is-display-only.md)).

## Rebuild

Needs Node 22 or later. `make ui-build` runs the same commands.

```bash
cd services/agent_api/ui
OPENUI_TELEMETRY_DISABLED=1 DO_NOT_TRACK=1 npm ci --ignore-scripts
node build.mjs     # writes ../agent_api/static/openui-card.js and openui-card.js.sha256
OPENUI_TELEMETRY_DISABLED=1 DO_NOT_TRACK=1 node gen-prompt.mjs
npm test           # or: make ui-test
```

Always use `--ignore-scripts`. `@openuidev/lang-core` has a `postinstall` script that sends install telemetry to PostHog. The two environment variables are a second guard in case someone forgets the flag.

`build.mjs` fails if the bundle contains telemetry, network APIs, dynamic code or unexpected URLs. You can also run the check on its own: `node check-bundle.mjs`.

The prompt generator uses the library's component signatures and adds the agent's draft and approval rules. It disables OpenUI telemetry before import and traps fetch calls. Node tests check the committed prompt for drift and run its example through the real parser and renderer.

## Verify the committed bundle

```bash
sha256sum ../agent_api/static/openui-card.js
cat ../agent_api/static/openui-card.js.sha256
```

Current SHA-256: `a16c0c08f813f5bd5d2efe19f0525b0c3e3ad9b6c70d5dd15c6e22024e6298da` (521,375 bytes, 158 KB gzipped). Two clean `npm ci --ignore-scripts && node build.mjs` runs produced this same hash on Linux x64 with Node 24.22.1. A Node test also checks that the committed file matches its `.sha256` file and passes the bundle check.

## Pinned versions

Exact versions in `package.json`; the full tree is in `package-lock.json`.

| Package | Version | License | In the bundle | Why |
|---|---|---|---|---|
| `@openuidev/react-lang` | 1.3.0 | MIT | yes | `Renderer`, `defineComponent`, `createLibrary` |
| `@openuidev/lang-core` | 1.3.0 | MIT | yes, telemetry removed | parser (via react-lang) |
| `@openuidev/observability` | 0.0.4 | MIT | yes | in-memory event bus used by react-lang; no network |
| `@openuidev/devtools` | 0.3.2 | MIT | no, replaced by a stub | transitive; loads a script from cdn.jsdelivr.net |
| `lucide-react` | 0.575.0 | ISC | no | dependency of devtools only |
| `react`, `react-dom` | 19.3.1 | MIT | yes | peer dependency of react-lang |
| `scheduler` | 0.28.0 | MIT | yes | dependency of react-dom |
| `zod` | 4.6.7 | MIT | yes, English locale only | prop schemas (peer dependency) |
| `esbuild` | 0.28.2 | MIT | no (build tool) | bundler |

Bundle size by package (minified): react-dom 205 KB, zod 186 KB, lang-core 79 KB, react-lang 19 KB, react 8 KB, the rest under 10 KB.

## What was reviewed, and what the build changes

- **`@openuidev/lang-core` `postinstall`**: sends install telemetry (random install id, salted project hash, versions, CI and Docker flags) to a PostHog proxy at a CloudFront host. Disabled by `--ignore-scripts` and the env vars. No `~/.config/openui/telemetry.json` was written on the build machine, which shows the hook never ran.
- **`@openuidev/lang-core` runtime telemetry**: `createParser().parse()` and `generateSystemPrompt()` can `fetch` the same endpoint. It is opt-in (`OPENUI_RUNTIME_TELEMETRY_ENABLED=1`) and skips browsers, but the code, host and API key would still ship. `build.mjs` turns `postCapture`, `prepareParserParseTelemetry` and `recordSystemPromptGeneration` into no-ops and blanks the endpoint. Each patch must match exactly once, so a version bump that moves the code fails the build.
- **`@openuidev/devtools`**: fetches `devtools.browser.js` from cdn.jsdelivr.net. react-lang imports it only when `NODE_ENV` is `development`. The build sets `NODE_ENV=production` and also aliases the package to `src/devtools-stub.js`.
- **`@openuidev/observability`**: an in-memory listener bus. No network. Bundled.
- **`@openuidev/react-lang` and `lang-core`**: no `innerHTML` or `dangerouslySetInnerHTML`. The `Renderer` never navigates by itself: built-in actions such as `@OpenUrl` only reach an `onAction` callback, and the page passes none. `Query()` and `Mutation()` need a `toolProvider`, and the page passes none.
- **zod**: lang-core imports it as a namespace, so all 63 locales were bundled (about 160 KB minified). The build keeps only English. `src/zod-config.js` sets zod's `jitless` option and is the first import of `src/main.js`, so it runs before lang-core and react-lang create their schemas. Otherwise every `z.object()` created earlier probes `new Function("")`; the probe is caught, but the browser still reports a CSP `script-src` violation for it. `test/bundle-csp.test.mjs` checks this on the built bundle.
- **Bundle scan** (`check-bundle.mjs`): no `posthog`, `telemetry`, `cloudfront`, `jsdelivr`, `phc_` keys, `fetch(`, `XMLHttpRequest`, `sendBeacon`, `WebSocket`, `EventSource`, dynamic `import(`, `eval(` or `new Function(`. URLs are only allowed from a short list of strings that are never requested: error-message links (react.dev, openui.com docs, zod.dev), JSON Schema `$schema` ids, XML namespace names, lang-core's prompt example text and zod's IPv6 parser.
- `react-dom` contains the code that handles `dangerouslySetInnerHTML`, so that rule is checked on `src/` instead (Node test).

## Files

- `src/library.js`: the only components a model may use (`Card`, `Stat`, `Badge`, `Text`, `RequestApproval`).
- `src/main.js`: mounts the card from the page JSON and reads the approval form token from the server-rendered `data-csrf-token`.
- `src/zod-config.js`: turns off zod's JIT before any schema exists (first import).
- `src/devtools-stub.js`, `src/zod-locales-en-only.js`: build-time replacements.
- `build.mjs`, `check-bundle.mjs`: build and scan.
- `test/card.test.mjs`: the real parser and renderer on the scripted card and on forged cards. `test/fixtures/scripted-card.openui` is the scripted model's card; a Python test in `services/scripted_llm` keeps it in sync.
- `test/bundle-csp.test.mjs`: runs the built bundle in a Node `vm` context with a minimal DOM, code generation from strings turned off and `Function`/`eval` trapped, renders the scripted card and checks that nothing built code from a string (no CSP violation report).
