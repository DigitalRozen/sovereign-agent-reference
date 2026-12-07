// The only components a model may use in an OpenUI card on the run page.
//
// Rules (ADR-0011):
// - Everything the model writes is rendered as React text. No HTML, no markdown,
//   no links, no images, no styles from the model.
// - There is one action: RequestApproval(draftId). It becomes a plain HTML form that
//   POSTs to a fixed path, /agent/drafts/<int>/approve. The id must be a positive
//   integer and equal the draft id the server verified for this run; otherwise the
//   button is rendered disabled.
// - The form's only field is the session's CSRF token, from the page (CsrfToken), never
//   from the model. Without a well-formed token the button is rendered disabled.
// - The server decides. It checks the user's own token, the role and "no self-approval"
//   (ADR-0004). A card that claims "approved" changes nothing.
//
// Plain createElement instead of JSX, so Node can import this file in tests unbuilt.

// First, so zod never probes `new Function` (see zod-config.js).
import "./zod-config.js";
import { createLibrary, defineComponent } from "@openuidev/react-lang";
import { createContext, createElement as h, useContext } from "react";
import { z } from "zod";

const MAX_TEXT = 300;

/** Model values become short plain strings. Anything else becomes "". */
export function text(value) {
  if (typeof value === "string") return value.slice(0, MAX_TEXT);
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return "";
}

/** The draft id the server verified for this run, or null. Set by the page, not the model. */
export const VerifiedDraftId = createContext(null);

export function isDraftId(value) {
  return Number.isSafeInteger(value) && value > 0;
}

/** The session's CSRF token, from the server-rendered page. Not from the model. */
export const CsrfToken = createContext(null);

/** Shape of the server's tokens: secrets.token_urlsafe(32) is 43 URL-safe characters. */
export function isCsrfToken(value) {
  return typeof value === "string" && /^[A-Za-z0-9_-]{32,128}$/.test(value);
}

/** The single URL template a card can submit to. */
export function approveUrl(draftId) {
  if (!isDraftId(draftId)) throw new Error("draft id must be a positive integer");
  return `/agent/drafts/${draftId}/approve`;
}

const Card = defineComponent({
  name: "Card",
  description: "A titled card that holds other components.",
  props: z.object({
    title: z.string().describe("Card title"),
    children: z.array(z.any()).describe("Components shown in the card"),
  }),
  component: ({ props, renderNode }) =>
    h(
      "section",
      { className: "oui-card" },
      h("h3", null, text(props.title)),
      h("div", { className: "oui-body" }, Array.isArray(props.children) ? renderNode(props.children) : null),
    ),
});

const Stat = defineComponent({
  name: "Stat",
  description: "A labelled value, for example a quantity or a total.",
  props: z.object({
    label: z.string().describe("What the value is"),
    value: z.union([z.string(), z.number()]).describe("The value, as text or a number"),
  }),
  component: ({ props }) =>
    h(
      "div",
      { className: "oui-stat" },
      h("span", { className: "oui-label" }, text(props.label)),
      h("span", { className: "oui-value" }, text(props.value)),
    ),
});

const Badge = defineComponent({
  name: "Badge",
  description: "A short status label, as the model understands it.",
  props: z.object({ label: z.string().describe("Status text") }),
  component: ({ props }) =>
    h("span", { className: "oui-badge", title: "What the model says. Not verified." }, text(props.label)),
});

const Text = defineComponent({
  name: "Text",
  description: "A paragraph of plain text.",
  props: z.object({ content: z.string().describe("Plain text, no markup") }),
  component: ({ props }) => h("p", { className: "oui-text" }, text(props.content)),
});

function unavailable(reason) {
  return h("button", { type: "button", className: "oui-action", disabled: true }, `Approval unavailable: ${reason}`);
}

function RequestApprovalView({ props }) {
  const verified = useContext(VerifiedDraftId);
  const csrfToken = useContext(CsrfToken);
  // Only draftId is read from the model. Any other argument it passes is ignored.
  const draftId = props.draftId;
  if (!isDraftId(draftId) || draftId !== verified) return unavailable("draft not verified by the server");
  if (!isCsrfToken(csrfToken)) return unavailable("no session token on this page");
  return h(
    "form",
    { method: "post", action: approveUrl(draftId), className: "oui-action-form" },
    h("input", { type: "hidden", name: "csrf_token", value: csrfToken }),
    h("button", { type: "submit", className: "oui-action" }, "Approve (manager only)"),
    h(
      "span",
      { className: "oui-hint" },
      "Sends an approval request. The server checks your role and that you did not request this draft.",
    ),
  );
}

const RequestApproval = defineComponent({
  name: "RequestApproval",
  description: "The only action: ask the server to approve this draft. The server decides.",
  props: z.object({ draftId: z.number().int().positive().describe("The draft id") }),
  component: RequestApprovalView,
});

export const library = createLibrary({
  components: [Card, Stat, Badge, Text, RequestApproval],
  root: "Card",
});
