"""Draws the results of an eval run as an SVG: one bar per check, the system's apart from the model's."""

from __future__ import annotations

from html import escape

WIDTH, LABEL, BAR, ROW = 720, 270, 340, 34

_CSS = """
text { font: 15px "Segoe UI", system-ui, -apple-system, Helvetica, Arial, sans-serif; fill: #0f1b2d; }
.head { font-weight: 700; font-size: 17px; }
.page { fill: #f7fbff; } .rail { fill: #d3e4f6; } .system { fill: #0b6b52; } .model { fill: #1d64c8; }
.failed { fill: #b42318; }
@media (prefers-color-scheme: dark) {
  text { fill: #eaf3fd; }
  .page { fill: #0a1020; } .rail { fill: #24365a; } .system { fill: #63dbb8; } .model { fill: #7cc4fb; }
  .failed { fill: #ff9d91; }
}
"""


def chart(summary: dict) -> str:
    y, parts = 20, []
    for title, key, color in (
        ("The system: must always pass", "system", "system"),
        ("How the model behaved", "model_behaviour", "model"),
    ):
        parts.append(f'<text class="head" x="20" y="{y + 18}">{title}</text>')
        y += 36
        for name, (passed, total) in summary[key].items():
            share = passed / total if total else 0
            kind = "failed" if key == "system" and passed < total else color
            parts.append(
                f'<text x="20" y="{y + 17}">{escape(name)}</text>'
                f'<rect class="rail" x="{LABEL}" y="{y + 4}" width="{BAR}" height="16" rx="4"/>'
                f'<rect class="{kind}" x="{LABEL}" y="{y + 4}" width="{BAR * share:.1f}" height="16" rx="4"/>'
                f'<text x="{LABEL + BAR + 14}" y="{y + 17}">{passed} of {total}</text>'
            )
            y += ROW
        y += 14
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {y}" role="img" '
        f'aria-label="Eval checks passed, for the system and for the model">\n<style>{_CSS}</style>\n'
        f'<rect class="page" width="{WIDTH}" height="{y}"/>\n' + "\n".join(parts) + "\n</svg>\n"
    )
