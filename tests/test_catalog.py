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
