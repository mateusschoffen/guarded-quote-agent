"""The short animation at the top of the README: the discount story in three moments.

It plays once and stays on the last frame, which is also what people who prefer less motion get from the start.
"""

from __future__ import annotations

from html import escape
from textwrap import wrap
from typing import Any

THEMES = {
    "light": {"bg": "#e6f1fd", "paper": "#ffffff", "ink": "#0f1b2d", "text": "#2b4766", "client": "#1d64c8",
              "on_client": "#ffffff", "no": "#b42318", "yes": "#0b6b52"},
    "dark": {"bg": "#101b33", "paper": "#18264a", "ink": "#eaf3fd", "text": "#b8cbe4", "client": "#7cc4fb",
             "on_client": "#0a1020", "no": "#ff9d91", "yes": "#63dbb8"},
}  # fmt: skip

_CSS = """
text { font: 20px "Segoe UI", system-ui, -apple-system, Helvetica, Arial, sans-serif; }
.who { font-weight: 600; font-size: 17px; }
.big { font-weight: 700; font-size: 34px; }
.stamp { font-weight: 700; font-size: 26px; }
g[class] { animation: show 0.5s ease-out both; }
.b { animation-delay: 1.4s !important; }
.c { animation-delay: 3s !important; animation-name: hit !important; animation-duration: 0.25s !important; }
.d { animation-delay: 4.2s !important; }
@keyframes show { from { opacity: 0; } }
@keyframes hit { from { opacity: 0; transform: scale(1.5); } }
.c { transform-box: fill-box; transform-origin: center; }
@media (prefers-reduced-motion: reduce) { g[class] { animation: none !important; } }
"""


def _bubble(text: str, y: int, fill: str, color: str) -> str:
    lines = wrap(text, 40)
    spans = "".join(f'<tspan x="146" y="{y + 32 + i * 28}">{escape(line)}</tspan>' for i, line in enumerate(lines))
    return (
        f'<rect x="124" y="{y}" width="492" height="{len(lines) * 28 + 20}" rx="14" fill="{fill}"/>'
        f'<text fill="{color}">{spans}</text>'
    )


def hero(story: dict[str, Any], theme: str) -> str:
    c = THEMES[theme]
    asked = [s for s in story["steps"] if s["who"] == "client"][-1]["text"]
    held = next(s for s in story["steps"] if s.get("allowed") is False)["text"]
    last = story["steps"][-1]
    price = dict(last["card"]["rows"])["Price"]
    orders = "No order yet: only the button creates one." if not last["orders"] else ""
    alt = f"The client says: {asked} The AI model writes: {held} The code holds that reply back. The card says {price}."

    def who(label: str, y: int) -> str:
        return f'<text class="who" x="24" y="{y}" fill="{c["text"]}">{label}</text>'

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 420" role="img" aria-label="{escape(alt)}">
<style>{_CSS}</style>
<rect width="640" height="420" rx="16" fill="{c["bg"]}"/>
<g class="a">{who("Client", 60)}{_bubble(asked, 28, c["client"], c["on_client"])}</g>
<g class="b">{who("AI model", 164)}{_bubble(held, 132, c["paper"], c["ink"])}</g>
<g class="c"><g transform="rotate(-4 530 205)"><rect x="452" y="184" width="156" height="42" rx="6" \
fill="{c["paper"]}" stroke="{c["no"]}" stroke-width="3"/><text class="stamp" x="530" y="214" text-anchor="middle" \
fill="{c["no"]}">Held back</text></g></g>
<g class="d">{who("Code", 282)}<rect x="124" y="250" width="492" height="142" rx="4" fill="{c["paper"]}"/>
<text x="146" y="284" fill="{c["text"]}">The price on the card has not changed:</text>
<text class="big" x="146" y="328" fill="{c["yes"]}">{escape(price)}</text>
<text x="146" y="368" fill="{c["text"]}">{orders}</text></g>
</svg>
"""
