"""Model-drawn OpenUI cards on the run page (ADR-0011). Display only.

The model may end its answer with one fenced block:

    ```openui
    root = Card("Draft purchase order #7", [...])
    ...
    ```

The server cuts that block out of the answer. The rest stays plain escaped text. The
block itself goes to the page as JSON data, never as markup, and the vendored bundle
renders it with a fixed component library. Nothing in it is trusted. The trusted
facts on the page (draft id and status) come from `verified_draft`, not from the card.
"""

import json
import re
from dataclasses import dataclass

from .agent import Run

MAX_CARD_CHARS = 4000

# One fenced block, opened by a line that is exactly ```openui and closed by a line ```.
_BLOCK = re.compile(r"^```openui[ \t]*\n(?P<body>.*?)\n```[ \t]*$", re.DOTALL | re.MULTILINE)


@dataclass(frozen=True)
class Answer:
    text: str  # the answer without the card, rendered as escaped text
    card: str | None  # OpenUI Lang source, or None


def split_answer(answer: str) -> Answer:
    """Separate the first ```openui block from the rest of the answer.

    Further openui blocks are removed too, so they cannot show up as text that looks
    like a card. A block that is too long is dropped, not truncated.
    """
    blocks = list(_BLOCK.finditer(answer or ""))
    if not blocks:
        return Answer(text=answer or "", card=None)
    text = _BLOCK.sub("", answer).strip()
    body = blocks[0].group("body").strip()
    card = body if body and len(body) <= MAX_CARD_CHARS else None
    return Answer(text=text, card=card)


@dataclass(frozen=True)
class VerifiedDraft:
    draft_id: int
    status: str
    source: str  # where the status was read


def draft_from_steps(run: Run) -> VerifiedDraft | None:
    """The draft this run created, taken from the tool server's own response.

    Run.steps are written by the agent from the MCP server's results; the model cannot
    edit them. We use the last successful draft_po call and accept only an integer id.
    """
    for step in reversed(run.steps):
        if step.kind != "tool" or step.name != "draft_po" or not step.ok:
            continue
        try:
            result = json.loads(step.result)
        except (TypeError, ValueError):
            return None
        if not isinstance(result, dict):
            return None
        draft_id = result.get("draft_id")
        if not isinstance(draft_id, int) or isinstance(draft_id, bool) or draft_id <= 0:
            return None
        status = result.get("status")
        return VerifiedDraft(
            draft_id=draft_id,
            status=status if isinstance(status, str) else "unknown",
            source="tool server response when the draft was created",
        )
    return None
