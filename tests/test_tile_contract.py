"""Qt-free contract test for plugin tile metadata (rendered by the `strand` desktop app)."""

from strand_splice.core.orchestrator import discover_splices

SHIPPED = ("brief", "browse", "dossier", "pulse", "react", "recall", "remember")
TOGGLEABLE = {"pulse": True, "react": True, "brief": False, "browse": False,
              "dossier": False, "recall": False, "remember": False}


def test_toggleable_is_bool_on_every_splice_and_set_for_shipped():
    splices = discover_splices()
    for name, splice in splices.items():
        assert isinstance(splice.toggleable, bool), name
    for name, expected in TOGGLEABLE.items():
        assert splices[name].toggleable is expected, name


def test_shipped_splices_are_discovered():
    assert set(SHIPPED) <= set(discover_splices())


def test_every_splice_defines_valid_tile_metadata():
    splices = discover_splices()
    assert splices
    for name, splice in splices.items():
        assert name == name.lower() and name.isidentifier(), name
        assert splice.intent in ("read", "write"), name
        assert isinstance(splice.description, str) and splice.description.strip(), name


def test_shipped_tile_descriptions_are_plain_english_and_fit_two_lines():
    splices = discover_splices()
    for name in SHIPPED:
        description = splices[name].description
        assert 45 <= len(description) <= 75, (name, len(description))
        assert "--" not in description, name
