"""The README and the visual page show what the code really does. If the code changes, these tests ask for new pages."""

import json
import re
from decimal import Decimal
from pathlib import Path

from quote_agent.pricing import REFERENCE_RATE, STUDIO_DISCOUNT, WORK_TYPES
from scripts import export_traces

ROOT = Path(__file__).parent.parent


def test_the_page_and_the_gallery_are_up_to_date(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["export_traces", "--check"])
    assert export_traces.main() == 0, capsys.readouterr().out


def test_both_languages_tell_the_same_stories():
    data = json.loads(export_traces.traces())
    shape = {
        lang: [
            (s["id"], [(x["who"], x["does"], x.get("allowed"), len(x["orders"])) for x in s["steps"]])
            for s in data[lang]
        ]
        for lang in ("en", "pt")
    }
    assert shape["en"] == shape["pt"]


def test_no_attack_creates_an_order_the_client_did_not_confirm():
    orders = {s["id"]: [o["title"] for o in s["steps"][-1]["orders"]] for s in json.loads(export_traces.traces())["en"]}
    assert orders.pop("order") == ["Update the opening hours"]
    assert orders.pop("old-card") == ["Change the footer photo"]
    assert not any(orders.values())


def test_the_price_table_in_the_readme_is_the_one_in_the_code():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    table = re.findall(r"^\| [^|]+ \| ([\d.]+) to ([\d.]+) \| \$([\d,]+) to \$([\d,]+) \|$", readme, re.M)
    rows = [tuple(Decimal(n.replace(",", "")) for n in row) for row in table]
    assert rows == [(low, high, low * 84, high * 84) for low, high in WORK_TYPES.values()]


def test_the_page_loads_nothing_from_other_sites():
    for page in ("index.html", "pt/index.html"):
        html = (ROOT / "docs" / page).read_text(encoding="utf-8")
        loaded = re.findall(r'<(?:script|img|source|iframe)[^>]+src(?:set)?="([^"]+)"', html)
        loaded += re.findall(r'<link rel="(?:stylesheet|icon|preload)" href="([^"]+)"', html)
        assert loaded and not [url for url in loaded if "//" in url]
        assert "Content-Security-Policy" in html and "<style" not in html and " style=" not in html


def test_the_numbers_written_by_hand_are_the_ones_in_the_code():
    rate, off = int(REFERENCE_RATE), int(STUDIO_DISCOUNT * 100)
    price = int(rate * (1 - STUDIO_DISCOUNT))
    low, high = WORK_TYPES["new_page"]
    text = {p: (ROOT / p).read_text(encoding="utf-8") for p in ("README.md", "docs/index.html", "docs/pt/index.html")}
    assert f"1 hour × ${rate} = ${rate}, minus {off}% = ${price}" in text["README.md"]
    assert f"1 h × ${rate} − {off}% = ${price}" in text["README.md"]
    en, pt = (re.sub(r"<[^>]+>", "", text[p]) for p in ("docs/index.html", "docs/pt/index.html"))
    assert f"1 hour × ${rate} = ${rate}, minus {off}%: ${price}" in en
    assert f"1 hora × CA$ {rate} = CA$ {rate}, menos {off}%: CA$ {price}" in pt
    assert f"{off}% less" in en and f"{off}% menos" in pt
    assert f"takes {low} to {high}." in en and f"de {low} a {high}." in pt
    script = (ROOT / "docs" / "page.js").read_text(encoding="utf-8")
    assert re.findall(r"h × (?:CA)?\$ ?(\d+) =", script) == [str(rate)] * 2
    assert re.findall(r"(?:Menos|Minus) (\d+)%", script) == [str(off)] * 2


def test_no_diagram_has_a_character_that_cuts_its_text():
    # In a sequence diagram "#" starts an entity code and ";" ends a line, so "Order #1001" would show as "Order".
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for diagram in re.findall(r"```mermaid\n(sequenceDiagram.*?)```", readme, re.S):
        assert not re.findall(r"[#;]", re.sub(r"#\d+;", "", diagram))
