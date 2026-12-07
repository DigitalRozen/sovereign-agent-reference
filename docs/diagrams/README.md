# Diagrams

| File | What it is |
|---|---|
| `openui-card-flow.html` | Source of truth. Self-contained HTML with one inline SVG. |
| `openui-card-flow.svg` | Exported SVG. No external fonts or requests. |
| `openui-card-flow.png` | 2x render (2288 x 2000) used in the README and ADR-0011. |

## How it was made

- Tool: the `diagram-design` Claude Code plugin, version 2.6.193 (skill `diagram-design:diagram-design`).
- Visual type: swimlane, with the "secure paved road" semantic pattern (trust boundary, permitted and blocked paths).
- Brand profile: `digital-rozen` (dark), from `~/.diagram-design/profiles/digital-rozen.md`.
- Font source: `system`. The files load no web fonts. Text asks for Heebo and Geist Mono and falls back to Arial and the platform monospace font, so the SVG can look slightly different on a machine without those fonts. The PNG was rendered with both installed.
- Content follows [ADR-0011](../adr/0011-model-generated-ui-is-display-only.md), [ADR-0004](../adr/0004-human-approval-server-checked.md), `services/agent_api/agent_api/openui.py` and `web.py`.

## Regenerate

Edit `openui-card-flow.html`, then run from the repository root. `SKILL_DIR` is the installed plugin's skill folder.

```sh
SKILL_DIR=~/.claude/plugins/cache/diagram-design/diagram-design/2.6.193/skills/diagram-design

# Checks: accessible SVG contract, offline safety, connector geometry
python3 "$SKILL_DIR/scripts/self_check.py" --offline docs/diagrams/openui-card-flow.html
python3 "$SKILL_DIR/scripts/verify_geometry.py" docs/diagrams/openui-card-flow.html

# SVG, without any font import
python3 "$SKILL_DIR/scripts/export_svg.py" docs/diagrams/openui-card-flow.html \
  docs/diagrams/openui-card-flow.svg --system-fonts

# PNG at 2x with headless Chrome (the viewBox is 1144 x 1000)
tmp=$(mktemp -d)
printf '<!DOCTYPE html><html><head><style>html,body{margin:0;background:#0b0e10}img{display:block;width:1144px;height:1000px}</style></head><body><img src="file://%s"></body></html>' \
  "$(realpath docs/diagrams/openui-card-flow.svg)" > "$tmp/page.html"
google-chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars \
  --force-device-scale-factor=2 --window-size=1144,1000 \
  --screenshot="$PWD/docs/diagrams/openui-card-flow.png" "file://$tmp/page.html"
rm -rf "$tmp"
```

The plugin's own `export_png.py` does the same through Python Playwright, if that is installed.
