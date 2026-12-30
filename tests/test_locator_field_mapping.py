import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import locators  # noqa: E402

DEFAULT_CONFIG = SCRIPTS_DIR / "config.yaml"


def _trial_folders() -> set[Path]:
    return set(Path(tempfile.gettempdir()).glob(f"{locators.TRIAL_PREFIX}*"))


class FieldMappingTests(unittest.TestCase):

    def test_configured_field_mappings_build(self):
        """Check that ArcGIS accepts every configured field mapping."""
        config_path = Path(os.environ.get("LOCATOR_CONFIG", DEFAULT_CONFIG)).resolve()
        with config_path.open() as config_file:
            config = locators._resolve_paths(
                yaml.safe_load(config_file), config_path.parent)

        _, _, locator_data = locators._parse_locator_config(
            config["locators"]["builds"], config["locators"]["source_data"])
        self.assertTrue(locator_data, "No locator builds are configured")

        existing = _trial_folders()
        try:
            locators._trial_build_locators(locator_data)
        finally:
            self.assertFalse(
                _trial_folders() - existing, "Trial build left temporary data behind")


if __name__ == "__main__":
    unittest.main()
