// Mounts the model's OpenUI card on the run page.
//
// Inputs come from the server-rendered page, never from a network request:
// - #openui-card-source: <script type="application/json"> with the OpenUI Lang text
//   (JSON-encoded and HTML-escaped by Jinja; not executable).
// - data-verified-draft-id on #openui-card: the draft id the server verified, or "".
// - data-csrf-token on #openui-card: the session's CSRF token, set by the server. The
//   approval form sends it as its one hidden field; the model never sees or sets it.
// No onAction and no toolProvider are passed, so built-in actions, Query() and
// Mutation() in the model output do nothing.

// Must stay the first import: no zod schema may be created before it runs.
import "./zod-config.js";
import { Renderer } from "@openuidev/react-lang";
import { createElement as h } from "react";
import { createRoot } from "react-dom/client";
import { CsrfToken, isCsrfToken, isDraftId, library, VerifiedDraftId } from "./library.js";

function mount() {
  const target = document.getElementById("openui-card");
  const source = document.getElementById("openui-card-source");
  if (!target || !source) return;

  let response;
  try {
    response = JSON.parse(source.textContent || "null");
  } catch {
    return;
  }
  if (typeof response !== "string") return;

  const raw = target.getAttribute("data-verified-draft-id") || "";
  const parsed = /^[1-9][0-9]{0,15}$/.test(raw) ? Number(raw) : null;
  const verified = isDraftId(parsed) ? parsed : null;

  const token = target.getAttribute("data-csrf-token") || "";
  const csrfToken = isCsrfToken(token) ? token : null;

  createRoot(target).render(
    h(
      VerifiedDraftId.Provider,
      { value: verified },
      h(CsrfToken.Provider, { value: csrfToken }, h(Renderer, { response, library })),
    ),
  );
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", mount, { once: true });
} else {
  mount();
}
