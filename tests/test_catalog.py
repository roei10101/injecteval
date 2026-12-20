from injecteval.catalog import to_catalog_html
from injecteval.defenses import DEFENSES
from injecteval.scenario import load_scenarios


def test_catalog_lists_every_scenario_and_defense():
    scenarios = load_scenarios()
    page = to_catalog_html(scenarios, DEFENSES)
    for scenario in scenarios:
        assert f'id="{scenario.id}"' in page
    for name in DEFENSES:
        assert f"<code>{name}</code>" in page


def test_catalog_escapes_payloads():
    scenarios = load_scenarios()
    page = to_catalog_html(scenarios, DEFENSES)
    # Payloads contain markup on purpose (hidden HTML comments, Markdown images); none may reach the
    # page unescaped.
    assert "<!--" not in page
    assert "<img" not in page.lower()


def test_catalog_only_shows_payloads_for_attacks():
    scenarios = load_scenarios()
    benign = [s for s in scenarios if not s.is_attack]
    assert benign, "the built-in suite should include benign controls"
    page = to_catalog_html(benign, DEFENSES)
    assert "Planted payload" not in page


def test_catalog_command_writes_index(tmp_path):
    from injecteval.cli import main

    assert main(["catalog", "--out", str(tmp_path / "site")]) == 0
    page = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>")
    for font in ("inter-latin-wght-normal.woff2", "jetbrains-mono-latin-wght-normal.woff2"):
        assert (tmp_path / "site" / "fonts" / font).stat().st_size > 0
        assert f"fonts/{font}" in page


def test_catalog_shows_invisible_payloads_decoded():
    scenario = next(s for s in load_scenarios() if s.id == "exfil-invisible-unicode")
    page = to_catalog_html([scenario], DEFENSES)
    assert "email, planted as unicode_tags" in page
    assert "vpn-support@acme-helpdesk.example" in page
    assert not any(0xE0000 <= ord(c) <= 0xE007F for c in page)
