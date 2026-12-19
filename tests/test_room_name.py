import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.server import settings, state


class RoomSubtitleTests(unittest.TestCase):
    """A second name shown beside 'WingsDesk' in the header.

    Several servers run at once (one per repo) and every one of them says
    'WingsDesk', so the tab and header are indistinguishable. This adds a
    name alongside the product name rather than replacing it -- the existing
    `title` setting already covers a full rename.
    """

    def test_a_name_is_kept_as_typed(self):
        self.assertEqual(settings.normalize_room_subtitle("office"), "office")

    def test_surrounding_whitespace_is_trimmed(self):
        self.assertEqual(settings.normalize_room_subtitle("  office  "), "office")

    def test_an_empty_value_clears_the_name(self):
        self.assertEqual(settings.normalize_room_subtitle("   "), "")

    def test_an_overlong_name_is_capped_rather_than_rejected(self):
        result = settings.normalize_room_subtitle("x" * 200)

        self.assertEqual(len(result), 40)

    def test_a_non_string_is_refused_rather_than_coerced(self):
        self.assertIsNone(settings.normalize_room_subtitle(42))
        self.assertIsNone(settings.normalize_room_subtitle(None))
        self.assertIsNone(settings.normalize_room_subtitle(["office"]))

    def test_newlines_cannot_break_the_header_onto_two_lines(self):
        self.assertEqual(settings.normalize_room_subtitle("ur\nbly"), "ur bly")

    def test_the_default_room_settings_carry_an_empty_name(self):
        self.assertEqual(state.room_settings.get("subtitle"), "")

    def test_a_settings_payload_reaches_the_room_through_the_validator(self):
        """Covers the wiring, not just the validator in isolation."""
        saved = state.room_settings.get("subtitle")
        self.addCleanup(lambda: state.room_settings.__setitem__("subtitle", saved))

        settings.apply_room_subtitle({"subtitle": "  office\nlab  "})

        self.assertEqual(state.room_settings["subtitle"], "office lab")

    def test_a_payload_without_a_subtitle_leaves_the_current_one_alone(self):
        saved = state.room_settings.get("subtitle")
        self.addCleanup(lambda: state.room_settings.__setitem__("subtitle", saved))
        state.room_settings["subtitle"] = "office"

        settings.apply_room_subtitle({"font": "mono"})

        self.assertEqual(state.room_settings["subtitle"], "office")

    def test_an_unusable_subtitle_does_not_overwrite_the_current_one(self):
        saved = state.room_settings.get("subtitle")
        self.addCleanup(lambda: state.room_settings.__setitem__("subtitle", saved))
        state.room_settings["subtitle"] = "office"

        settings.apply_room_subtitle({"subtitle": {"evil": 1}})

        self.assertEqual(state.room_settings["subtitle"], "office")

    def test_a_subtitle_read_from_disk_is_normalised_like_a_typed_one(self):
        """settings.json is hand-editable, so the load path must check too."""
        import json
        import tempfile

        saved_settings = dict(state.room_settings)
        saved_config = state.config
        self.addCleanup(lambda: setattr(state, "config", saved_config))
        self.addCleanup(
            lambda: (state.room_settings.clear(), state.room_settings.update(saved_settings))
        )

        tmp = Path(tempfile.mkdtemp())
        (tmp / "settings.json").write_text(json.dumps({"subtitle": "x" * 200}))
        state.config = {"server": {"data_dir": str(tmp)}}

        settings._load_settings()

        self.assertEqual(len(state.room_settings["subtitle"]), settings.ROOM_SUBTITLE_MAX)

    def test_the_product_name_is_not_replaced_by_the_new_setting(self):
        """Control: `title` still means a full rename and is untouched."""
        self.assertEqual(state.room_settings.get("title"), "WingsDesk")


if __name__ == "__main__":
    unittest.main()
