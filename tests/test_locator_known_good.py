import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import locators  # noqa: E402


class KnownGoodLocatorTests(unittest.TestCase):
    def test_parse_optional_known_good(self):
        builds = {"group": {
            "with_sample": {"source_layer": "source", "known_good": "Main Street"},
            "without_sample": {"source_layer": "source"},
        }}
        source = {"source": {"to": str(Path("staging.gdb") / "source")}}

        _, _, items = locators._parse_locator_config(builds, source)

        self.assertEqual(items[0]["known_good"], "Main Street")
        self.assertIsNone(items[1]["known_good"])

    @patch.object(locators, "_release_arcpy_locks")
    @patch.object(locators.arcpy.geocoding, "Locator")
    def test_known_good_reports_score(self, locator, release):
        locator.return_value.geocode.return_value = [
            {"Match_addr": "Main Street", "Score": 98.5}
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertTrue(locators._check_known_good(Path("staged.loc"), "Main St"))

        locator.return_value.geocode.assert_called_once_with("Main St", False)
        self.assertIn("Main Street", output.getvalue())
        self.assertIn("98.5", output.getvalue())
        release.assert_called_once()

    @patch.object(locators, "_release_arcpy_locks")
    @patch.object(locators.arcpy.geocoding, "Locator")
    def test_missing_score_and_unmatched_sample(self, locator, release):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            locator.return_value.geocode.return_value = [{"Match_addr": "Main Street"}]
            self.assertTrue(locators._check_known_good(Path("staged.loc"), "Main St"))
            locator.return_value.geocode.return_value = []
            self.assertFalse(locators._check_known_good(Path("staged.loc"), "Typo"))

        self.assertIn("unavailable", output.getvalue())
        self.assertIn("Warning", output.getvalue())

    @patch.object(locators, "_release_arcpy_locks")
    @patch.object(locators.arcpy.geocoding, "Locator")
    def test_geocode_error_is_a_warning(self, locator, release):
        locator.return_value.geocode.side_effect = RuntimeError("geocoding failed")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertFalse(locators._check_known_good(Path("staged.loc"), "Main St"))
        self.assertIn("Warning", output.getvalue())
        self.assertIn("geocoding failed", output.getvalue())
        release.assert_called_once()

    @patch.object(locators.arcpy.geocoding, "Locator")
    def test_blank_or_invalid_sample(self, locator):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertTrue(locators._check_known_good(Path("staged.loc"), "  "))
            self.assertFalse(locators._check_known_good(Path("staged.loc"), 123))
        locator.assert_not_called()
        self.assertIn("Warning", output.getvalue())

    @patch.object(locators, "_promote_locator")
    @patch.object(locators, "_delete_locator")
    @patch.object(locators, "_check_known_good")
    @patch.object(locators, "_locator_opens", return_value=True)
    @patch.object(locators, "create_individual_loc", return_value=True)
    @patch.object(locators, "_normalize_field_mapping", return_value=[])
    def test_failed_check_discards_staged_build_before_promotion(
        self, normalize, create, opens, check, delete, promote
    ):
        check.side_effect = [True, False]
        item = {
            "name": "example", "source_path": Path("source"), "source_layer": "source",
            "field_mapping": {}, "role": "PointAddress", "alt_name_fieldmap": None,
            "alt_role": None, "alt_name": None, "alt_name_table": None,
            "known_good": "Typo",
        }

        second = dict(item, name="second")
        self.assertIsNone(locators._build_locators([item, second], {}, Path("output")))
        self.assertEqual(check.call_count, 2)
        self.assertEqual(delete.call_count, 2)
        promote.assert_not_called()

    @patch.object(locators, "_promote_locator", return_value=True)
    @patch.object(locators, "_check_known_good")
    @patch.object(locators, "_locator_opens", return_value=True)
    @patch.object(locators, "create_individual_loc", return_value=True)
    @patch.object(locators, "_normalize_field_mapping", return_value=[])
    def test_omitted_sample_does_not_prevent_build(
        self, normalize, create, opens, check, promote
    ):
        item = {
            "name": "example", "source_path": Path("source"), "source_layer": "source",
            "field_mapping": {}, "role": "PointAddress", "alt_name_fieldmap": None,
            "alt_role": None, "alt_name": None, "alt_name_table": None,
        }

        self.assertTrue(locators._build_locators([item], {}, Path("output")))
        check.assert_not_called()
        promote.assert_called_once()

    @patch.object(locators, "publish_locator")
    @patch.object(locators, "_build_locators", return_value=None)
    @patch.object(locators, "_trial_build_locators")
    @patch.object(locators, "_sweep_staged_locators")
    @patch.object(locators, "_parse_locator_config", return_value=([], {}, []))
    def test_main_soft_exits_without_publishing(
        self, parse, sweep, trial, build, publish
    ):
        config = {
            "authentication": {
                "profiles": {"portal": "https://portal.example.com"},
                "portal_server_url": "https://server.example.com",
            },
            "locators": {"builds": {}, "source_data": {}},
        }
        output = io.StringIO()
        argv = ["locators.py", "--config", str(SCRIPTS_DIR / "templates" / "config.yaml")]
        with patch.object(sys, "argv", argv), \
                patch.object(locators.yaml, "safe_load", return_value=config), \
                contextlib.redirect_stdout(output):
            locators.main()
        publish.assert_not_called()
        self.assertIn("Warning", output.getvalue())
        self.assertIn("nothing was published", output.getvalue())

        build.return_value = False
        with patch.object(sys, "argv", argv), \
                patch.object(locators.yaml, "safe_load", return_value=config), \
                self.assertRaisesRegex(RuntimeError, "Locator build failed"):
            locators.main()
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
