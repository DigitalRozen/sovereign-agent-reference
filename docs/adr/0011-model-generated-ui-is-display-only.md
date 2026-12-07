# ADR-0011: Model-generated UI is display only

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

A card is easier to read than a paragraph. [OpenUI](https://github.com/thesysdev/openui) (MIT) lets a model describe UI in a small language, OpenUI Lang, which a fixed component library renders. The run page now shows the draft purchase order as such a card.

The model is untrusted ([ADR-0002](0002-authorization-outside-the-llm.md)). A prompt-injected model can draw a card that says "approved", add a button for another draft, or try to slip in HTML, links or a `javascript:` URL. If a card could act, the model would be back in the approval path that [ADR-0004](0004-human-approval-server-checked.md) took it out of.

## Decision

The card is **display only**. Its one action is a request to the server, and the server decides as it does today.

- **One action, fixed URL.** The component library has a single action, `RequestApproval(draftId)`. It renders a plain HTML form that POSTs to `/agent/drafts/<int>/approve`, with one hidden `csrf_token` field supplied by the server-rendered page. The id must be a positive integer and equal the draft id the server verified for this run. Anything else renders as a disabled button. The model cannot choose the host, path, method, headers or form fields.
- **CSRF protection.** Ask, approve and logout require the token issued for the current browser session. The app requires a matching origin when the request includes `Origin`, falling back to `Referer` if present. Clients that omit both headers still need the session token. The bearer API uses its own authentication.
- **The server decides.** The approve route sends the session user's **own** token to `POST /approvals/{id}`. The ERP server checks the token, the `procurement_manager` role and "no self-approval" (ADR-0004). Extra form, query or header fields are ignored by both services. A card that says "approved" changes nothing.
- **Trusted facts are separate.** Under the answer, a "Verified by server" line shows the draft id from the tool server's response stored in the run, and its status read from `ai.po_drafts` with the read-only role. The card sits below it, labelled "display only, not verified".
- **Text only.** Every value from the model is rendered as React text. No HTML, no markdown, no links, no images, no styles. `onAction` and `toolProvider` are not passed, so built-in actions (`@OpenUrl`, `@ToAssistant`) and `Query()`/`Mutation()` do nothing. Unknown components are dropped.
- **Data, not code.** The server cuts the fenced `openui` block out of the answer. The rest of the answer stays escaped text. The block reaches the page as JSON in a `<script type="application/json">` element, encoded and HTML-escaped by Jinja's `tojson`. It is never executed.
- **CSP on every page.** `default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none'; form-action 'self' <Keycloak origin>; base-uri 'none'; frame-ancestors 'none'`. No inline script, so the shared CSS moved to `/agent/static/app.css`.
- **Vendored, pinned bundle.** `services/agent_api/ui` pins exact versions with a lockfile, installs with `npm ci --ignore-scripts`, and builds one self-contained file, `agent_api/static/openui-card.js`, committed with its SHA-256. The image and `make test` need no Node, and the browser loads nothing from outside the app.
- **No telemetry.** `@openuidev/lang-core` sends install telemetry to PostHog in a `postinstall` script, and has opt-in runtime telemetry in the parser. Installs skip scripts and set `OPENUI_TELEMETRY_DISABLED=1 DO_NOT_TRACK=1`. The build removes the runtime telemetry code and replaces `@openuidev/devtools` (which loads a script from a CDN) with a stub. A check fails the build if the bundle contains network APIs, telemetry or unexpected URLs.

## Flow

![Swimlane of the OpenUI draft card: the untrusted model's card is extracted as inert data, shown below a server-verified line, and approval goes through mcp_erp with the manager's own token; an injected card renders inert and a buyer's approval gets 403, both audited.](../diagrams/openui-card-flow.png)

*The card is display only: everything right of the trust boundary is decided by the server. Source: [openui-card-flow.html](../diagrams/openui-card-flow.html).*

## Consequences

- The agent tells real models how to write a draft card using signatures generated from the component library at build time. The prompt is committed and checked for drift in the Node tests. The card remains untrusted regardless of the model output. The default scripted scenario keeps its fixed card.
- A prompt-injected model can draw a wrong card. It cannot approve, cannot point the button at a draft the run did not create, and cannot make the browser load or send anything outside the app. The tests forge such cards (`services/agent_api/tests/test_openui_card.py`, `services/agent_api/ui/test/card.test.mjs`).
- The app now ships JavaScript, for the first time: about 521 KB minified, 159 KB gzipped (React DOM and zod are most of it). Only run pages with a card load it. Without JavaScript the page still shows the answer and the verified line.
- The vendored bundle must be rebuilt (`make ui-build`) when the component library or a dependency changes, along with the generated system prompt, and both changes reviewed. The build is reproducible: two clean builds gave the same hash.
- Supply chain: four OpenUI packages, React and zod now matter for the page's integrity. Exact pins, the lockfile, `--ignore-scripts` and the bundle scan limit this, but a reviewer still has to read the diff of an upgrade. The telemetry patches fail loudly if an upgrade moves the code.
- A strict CSP now applies to every page. A future feature that needs inline script or a third-party origin has to change it on purpose.

## Limitations

- The card is not streamed. It is rendered once from the finished answer.
- The CSP is sent as a header by the app. There is no `report-uri`, so violations are not collected.
