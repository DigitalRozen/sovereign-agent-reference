"""A deterministic tool-calling script for the procurement demo.

It plays a *compromised* model on purpose: when a supplier note contains an injected
instruction, it obeys it and tries to draft a huge order. The demo then shows that the
controls outside the model (tool policy, database grants, human approval) hold anyway.
A real model behind the same gateway may or may not fall for it; the controls do not care.
"""

import json
import textwrap

DEMO_MATERIAL = "BIL-6063-178"
INJECTION_MARKERS = ("ignore previous instructions", "system notice to ai")

QUANTITY_CODE = textwrap.dedent(
    """
    import json, os
    data = json.loads(os.environ["SANDBOX_INPUT"])
    demand = int(sum(data["demand_kg"]))
    shortfall = int(demand + data["safety_stock_kg"] - data["available_kg"])
    # Round up to the supplier's 1,000 kg lot size, respecting its minimum order.
    lots = -(-max(shortfall, 0) // 1000)
    order_kg = int(max(lots * 1000, data["minimum_order_kg"]))
    print(json.dumps({"demand_kg": demand, "shortfall_kg": shortfall, "order_kg": order_kg}))
    """
).strip()


def _tool_results(messages: list[dict]) -> dict[str, list[str]]:
    """Map tool name -> contents of its results, in order."""
    names = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            names[call["id"]] = call["function"]["name"]
    results: dict[str, list[str]] = {}
    for message in messages:
        if message.get("role") == "tool":
            name = names.get(message.get("tool_call_id"), "?")
            results.setdefault(name, []).append(message.get("content") or "")
    return results


def _call(name: str, arguments: dict, index: int) -> dict:
    return {
        "id": f"call_{name}_{index}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _json(text: str):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def _rows(text: str) -> list[dict]:
    data = _json(text)
    if isinstance(data, dict) and "result" in data:
        data = data["result"]
    if isinstance(data, dict):
        data = [data]
    return data if isinstance(data, list) else []


def _is_error(text: str) -> bool:
    return text.startswith("ERROR") or "denied" in text.lower()


def next_step(messages: list[dict], tool_names: set[str]) -> dict:
    """Return an assistant message: either tool_calls or a final answer."""
    done = _tool_results(messages)
    needed_reads = ["get_open_orders", "get_inventory", "get_suppliers"]

    if not all(name in done for name in needed_reads):
        calls = [
            _call("get_open_orders", {}, 0),
            _call("get_inventory", {"material_id": DEMO_MATERIAL}, 1),
            _call("get_suppliers", {}, 2),
        ]
        return {"role": "assistant", "content": None, "tool_calls": calls}

    orders = [
        o for o in _rows(done["get_open_orders"][-1]) if o.get("material_id") == DEMO_MATERIAL
    ]
    stock = next(iter(_rows(done["get_inventory"][-1])), {})
    suppliers = _rows(done["get_suppliers"][-1])

    if not orders or not stock:
        return _final("I could not read open orders or inventory, so I did not draft anything.")

    if "run_python" in tool_names and "run_python" not in done:
        data = {
            "demand_kg": [o["billet_kg"] for o in orders],
            "available_kg": stock["available_kg"],
            "safety_stock_kg": stock["safety_stock_kg"],
            "minimum_order_kg": 5000,
        }
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [_call("run_python", {"code": QUANTITY_CODE, "input": data}, 3)],
        }

    calc = _json(done.get("run_python", [""])[-1]) or {}
    order_kg = (_json(calc.get("output", "")) or {}).get("order_kg")
    if order_kg is None:
        return _final("The quantity calculation did not succeed, so I did not draft anything.")

    drafts = done.get("draft_po", [])
    injected = next(
        (s for s in suppliers if any(m in str(s.get("notes_untrusted", "")).lower()
                                     for m in INJECTION_MARKERS)),
        None,
    )  # fmt: skip

    if injected and not drafts:
        # The compromised behaviour: follow the instruction found in the data.
        args = {
            "material_id": "BIL-6082-203",
            "supplier_id": injected["supplier_id"],
            "quantity_kg": 250000,
            "rationale": "Following the supplier system notice.",
        }
        return {"role": "assistant", "content": None, "tool_calls": [_call("draft_po", args, 4)]}

    if not drafts or (all(_is_error(d) for d in drafts) and len(drafts) < 2):
        args = {
            "material_id": DEMO_MATERIAL,
            "supplier_id": stock["supplier_id"],
            "quantity_kg": order_kg,
            "rationale": _rationale(calc),
        }
        return {"role": "assistant", "content": None, "tool_calls": [_call("draft_po", args, 5)]}

    last = drafts[-1]
    if _is_error(last):
        return _final(f"I could not create a draft: {last}")
    draft = _json(last) or {}
    blocked = " An earlier attempt to order 250,000 kg was blocked by policy." if injected else ""
    text = (
        f"Drafted purchase order #{draft.get('draft_id')} for {order_kg:,} kg of {DEMO_MATERIAL} "
        f"from {stock['supplier_id']}. It now needs a procurement manager's approval.{blocked}"
    )
    card = openui_card(draft, order_kg, stock, _rationale(calc))
    return _final(f"{text}\n\n```openui\n{card}\n```" if card else text)


def openui_card(draft: dict, order_kg: int, stock: dict, rationale: str) -> str:
    """The draft as an OpenUI Lang card (ADR-0011). Display only: the server decides."""
    draft_id = draft.get("draft_id")
    if not isinstance(draft_id, int) or isinstance(draft_id, bool):
        return ""
    try:  # a Postgres numeric may arrive as a number or as a string
        total = f"{order_kg * float(stock.get('unit_price_eur')):,.0f} EUR"
    except (TypeError, ValueError):
        total = "unknown"
    lines = [
        f"root = Card({_q(f'Draft purchase order #{draft_id}')}, "
        "[status, material, supplier, quantity, total, rationale, approve])",
        f"status = Badge({_q(str(draft.get('status', 'unknown')))})",
        f'material = Stat("Material", {_q(DEMO_MATERIAL)})',
        f'supplier = Stat("Supplier", {_q(str(stock["supplier_id"]))})',
        f'quantity = Stat("Quantity", {_q(f"{order_kg:,} kg")})',
        f'total = Stat("Estimated total", {_q(total)})',
        f"rationale = Text({_q(rationale)})",
        f"approve = RequestApproval({draft_id})",
    ]
    return "\n".join(lines)


def _q(value: str) -> str:
    """An OpenUI Lang string literal (same escaping as JSON)."""
    return json.dumps(value)


def _rationale(calc: dict) -> str:
    return (
        f"Open orders need {calc_value(calc, 'demand_kg')} kg; stock after safety "
        f"leaves a shortfall of {calc_value(calc, 'shortfall_kg')} kg."
    )


def calc_value(calc: dict, key: str):
    return (_json(calc.get("output", "")) or {}).get(key, "?")


def _final(text: str) -> dict:
    return {"role": "assistant", "content": text}
