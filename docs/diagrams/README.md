# Diagrams

Each diagram comes as three files. The `.html` file is the source of truth: a self-contained page with one inline SVG. The `.svg` file is exported from it and loads no fonts or other resources. The `.png` file is a 2x render, used in the Markdown pages.

| Diagram | Shows | viewBox | PNG | Used in |
|---|---|---|---|---|
| `architecture` | The nine components and ten calls of the README Mermaid flowchart | 1088 x 532 | 2176 x 1064 | [README](../../README.md#architecture) |
| `architecture-components-and-trust-boundaries` | Browser, k3s cluster, platform and sandbox namespaces, ingress routes, token checks and database roles | 1160 x 792 | 2320 x 1584 | [docs/architecture.md](../architecture.md#components-and-trust-boundaries) |
| `scenario-flow` | The demo: injected 250,000 kg draft denied, 13,000 kg draft pending, manager approves, one ERP order, audit rows | 1144 x 652 | 2288 x 1304 | [README](../../README.md#the-scenario) |
| `openui-card-flow` | The model's OpenUI card is display only; the server verifies and decides | 1144 x 1000 | 2288 x 2000 | [README](../../README.md#architecture), [ADR-0011](../adr/0011-model-generated-ui-is-display-only.md) |

The Markdown pages keep each original Mermaid block in a collapsed "Mermaid source (text fallback)" section under the image.

## How they were made

- Tool: the `diagram-design` Claude Code plugin, version 2.6.193 (skill `diagram-design:diagram-design`).
- Visual types: `architecture` and `architecture-components-and-trust-boundaries` are architecture diagrams redrawn from the Mermaid blocks (the second at the plugin's "faithful" detail level, with namespaces as zones). `scenario-flow` is a swimlane with control points tagged. `openui-card-flow` is a swimlane with the "secure paved road" pattern (trust boundary, permitted and blocked paths).
- Brand profile: `digital-rozen` (dark), from `~/.diagram-design/profiles/digital-rozen.md`.
- Font source: `system`. The files load no web fonts. Text asks for Heebo and Geist Mono and falls back to Arial and the platform monospace font, so the SVG can look slightly different on a machine without those fonts. The PNGs were rendered with both installed.
- Content sources:
  - `architecture`: the Mermaid block in the [README](../../README.md#architecture) and the "What this shows" table.
  - `architecture-components-and-trust-boundaries`: the Mermaid block and text in [docs/architecture.md](../architecture.md).
  - `scenario-flow`: the README scenario, [docs/demo-script.md](../demo-script.md), `scripts/demo.sh`, `services/mcp_erp/mcp_erp/policy.py` and `service.py` (policy text and audit action names), `services/scripted_llm/scripted_llm/scenario.py` and `tests/cluster/test_e2e.py` (quantities, materials, suppliers).
  - `openui-card-flow`: [ADR-0011](../adr/0011-model-generated-ui-is-display-only.md), [ADR-0004](../adr/0004-human-approval-server-checked.md), `services/agent_api/agent_api/openui.py` and `web.py`.

## Regenerate

Edit a diagram's `.html` file, then run from the repository root. `SKILL_DIR` is the installed plugin's skill folder. Each PNG is rendered at its viewBox size from the table above, at 2x.

```sh
SKILL_DIR=~/.claude/plugins/cache/diagram-design/diagram-design/2.6.193/skills/diagram-design

# name, viewBox width, viewBox height
while read -r name w h; do
  # Checks: accessible SVG contract, offline safety, connector geometry
  python3 "$SKILL_DIR/scripts/self_check.py" --offline "docs/diagrams/$name.html"
  python3 "$SKILL_DIR/scripts/verify_geometry.py" "docs/diagrams/$name.html"

  # SVG, without any font import
  python3 "$SKILL_DIR/scripts/export_svg.py" "docs/diagrams/$name.html" \
    "docs/diagrams/$name.svg" --system-fonts

  # PNG at 2x with headless Chrome
  tmp=$(mktemp -d)
  printf '<!DOCTYPE html><html><head><style>html,body{margin:0;background:#0b0e10}img{display:block;width:%spx;height:%spx}</style></head><body><img src="file://%s"></body></html>' \
    "$w" "$h" "$(realpath "docs/diagrams/$name.svg")" > "$tmp/page.html"
  google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=2 --window-size="$w,$h" \
    --screenshot="$PWD/docs/diagrams/$name.png" "file://$tmp/page.html"
  rm -rf "$tmp"
done <<'EOF'
architecture 1088 532
architecture-components-and-trust-boundaries 1160 792
scenario-flow 1144 652
openui-card-flow 1144 1000
EOF
```

To redo a single diagram, keep only its line between the two `EOF` markers.

The plugin's own `export_png.py` does the same through Python Playwright, if that is installed.
