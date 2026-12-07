import { writeFileSync } from "node:fs";

// Set these before importing OpenUI, including when run outside make.
process.env.OPENUI_TELEMETRY_DISABLED = "1";
process.env.DO_NOT_TRACK = "1";
process.env.OPENUI_RUNTIME_TELEMETRY_ENABLED = "0";

let attemptedFetch = false;
globalThis.fetch = () => {
  attemptedFetch = true;
  throw new Error("Card prompt generation must be offline");
};

const { library } = await import("./src/library.js");
const generated = library.prompt({ toolCalls: false, bindings: false, builtinFunctions: false });
if (attemptedFetch) throw new Error("OpenUI attempted network access during prompt generation");

// Keep the generated signatures. OpenUI's generic preamble assumes a UI-only
// reply and its streaming advice does not apply to our final-answer cards.
const signatures = generated
  .split("\n")
  .filter((line) => Object.keys(library.components).some((name) => line.startsWith(`${name}(`)));
if (signatures.length !== Object.keys(library.components).length) {
  throw new Error("OpenUI prompt format changed: expected one signature per component");
}

const fence = "```";
const prompt = `## Draft card (OpenUI Lang)

After creating a draft, end your final answer with exactly one fenced ${fence}openui block
describing the draft. Write any explanation before that block. If no draft was created,
omit the card. Use only the components below, starting with root = ${library.root}(...).
Put each assignment on its own line, use positional arguments and double-quote strings.
Reference child assignments by name in the root's children array.

${signatures.map((line) => line.replaceAll(" \u2014 ", ". ")).join("\n")}

Use exactly one RequestApproval, the only action, with the positive integer draft id
returned by the draft creation tool. Keep the draft pending human approval in both
the prose and the card. Never claim approval. Only a human procurement manager can
approve a draft.

Example final answer (replace the sample values and id with the tool results):

I created draft purchase order #42 for 120 units. It is pending human approval.

${fence}openui
root = Card("Draft purchase order #42", [status, quantity, note, approval])
status = Badge("Pending human approval")
quantity = Stat("Quantity", 120)
note = Text("Review the draft before approving.")
approval = RequestApproval(42)
${fence}
`;

if (process.argv.includes("--stdout")) {
  process.stdout.write(prompt);
} else {
  writeFileSync(new URL("../agent_api/card_prompt.txt", import.meta.url), prompt);
}
