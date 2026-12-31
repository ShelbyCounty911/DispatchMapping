import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import MagicMock, patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

locators = importlib.import_module("locators")
reporting = importlib.import_module("reporting")
vtpk = importlib.import_module("vectortilepackages")


class ReportTests(unittest.TestCase):
    def test_atomic_write_retries_windows_sharing_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "index.html"
            replace = reporting.os.replace
            attempts = []

            def intermittently_locked(source, destination):
                attempts.append(1)
                if len(attempts) < 3:
                    raise PermissionError("sharing violation")
                replace(source, destination)

            with patch.object(reporting.os, "replace", side_effect=intermittently_locked), \
                    patch.object(reporting.time, "sleep"):
                reporting._write_atomic(path, "complete")
            self.assertEqual(len(attempts), 3)
            self.assertEqual(path.read_text(encoding="utf-8"), "complete")

    def test_independent_reports_escape_names_and_hide_exceptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)

            def write(workflow):
                with reporting.RunReport(directory, workflow, "test") as report:
                    report.record("<script>", "warning", "safe & sound")

            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(write, ("locators", "vtpks")))
            for workflow in ("locators", "vtpks"):
                page = (directory / f"{workflow}.html").read_text(encoding="utf-8")
                self.assertIn("Warning", page)
                self.assertIn("&lt;script&gt;", page)
                self.assertIn("safe &amp; sound", page)
                self.assertIn("Completed:", page)
            index = (directory / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="locators.html"', index)
            self.assertIn('href="vtpks.html"', index)
            self.assertEqual(index.count('class="card warning"'), 2)

            with self.assertRaisesRegex(RuntimeError, "private detail"):
                with reporting.RunReport(directory, "vtpks", "publish") as report:
                    with report.step("Publish"):
                        raise RuntimeError("private detail")
            page = (directory / "vtpks.html").read_text(encoding="utf-8")
            self.assertIn("Failure", page)
            self.assertNotIn("private detail", page)

    def test_index_shows_placeholder_for_workflow_without_a_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            with reporting.RunReport(directory, "locators", "test"):
                pass
            index = (directory / "index.html").read_text(encoding="utf-8")
            self.assertIn('class="card success"', index)
            self.assertIn("No completed run recorded yet", index)

    def test_durations_use_days_hours_and_minutes(self):
        self.assertEqual(reporting.format_duration(1), "1 second")
        self.assertEqual(reporting.format_duration(994.7), "16 minutes and 35 seconds")
        self.assertEqual(reporting.format_duration(3599.6), "1 hour and 0 minutes")
        self.assertEqual(reporting.format_duration(7265), "2 hours and 1 minute")
        self.assertEqual(reporting.format_duration(86400), "1 day and 0 hours")
        self.assertEqual(reporting.format_duration(180000), "2 days and 2 hours")

    def test_invalid_or_unwritable_destination_fails(self):
        with self.assertRaises(ValueError):
            reporting.report_directory({"reporting": {"directory": ""}}, Path("config.yaml"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "not-a-directory"
            path.write_text("x")
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OSError):
                with reporting.RunReport(path, "vtpks", "build"):
                    pass
        self.assertEqual(
            reporting.report_directory(
                {"reporting": {"directory": "status"}}, Path("configs") / "config.yaml"
            ),
            Path("configs") / "status",
        )

    def test_report_failure_does_not_mask_workflow_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file"
            path.write_text("x")
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "workflow error"):
                    with reporting.RunReport(path, "vtpks", "build"):
                        raise RuntimeError("workflow error")


class WorkflowReportTests(unittest.TestCase):
    def test_locator_cli_failure_writes_report_and_exits_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            config = directory / "config.yaml"
            config.write_text(
                f"reporting:\n  directory: '{directory}'\n"
                "authentication: {}\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "locators.py"), "--config", str(config)],
                capture_output=True, text=True, encoding="utf-8",
                env={**os.environ, "PYTHONUTF8": "1"}, timeout=120,
            )
            self.assertNotEqual(result.returncode, 0)
            page = (directory / "locators.html").read_text(encoding="utf-8")
            self.assertIn("Failure", page)
            self.assertIn("Workflow", page)

    def locator_config(self, directory):
        return {
            "reporting": {"directory": str(directory)},
            "authentication": {
                "profiles": {"portal": "https://portal.example.com"},
                "portal_server_url": "https://server.example.com",
            },
            "locators": {"builds": {"group": {}}, "source_data": {}},
        }

    def vtpk_config(self, directory):
        return {
            "reporting": {"directory": str(directory)},
            "authentication": {"profiles": {"agol": "https://example.com"}},
            "vtpks": {"shared": {
                "tileindex": True, "profile": "agol", "project": "project.aprx",
                "builds": {"map": {"mapindex": 0, "description": "map"}},
            }},
        }

    @patch.object(locators, "publish_locator")
    @patch.object(locators, "_build_locators")
    @patch.object(locators, "_trial_build_locators")
    @patch.object(locators, "_sweep_staged_locators")
    @patch.object(locators, "_parse_locator_config", return_value=([], {}, []))
    def test_locator_warning_and_publish_failure(self, parse, sweep, trial, build, publish):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            config = self.locator_config(directory)
            args = ["locators.py", "--config", str(SCRIPTS / "templates" / "config.yaml")]
            with patch.object(sys, "argv", args), \
                    patch.object(locators.yaml, "safe_load", return_value=config):
                build.return_value = None
                locators.main()
                page = (directory / "locators.html").read_text(encoding="utf-8")
                self.assertIn("Warning", page)
                self.assertIn("not replaced or published", page)
                publish.assert_not_called()

                build.return_value = True
                publish.side_effect = RuntimeError("secret failure")
                with self.assertRaisesRegex(RuntimeError, "publications failed"):
                    locators.main()
                page = (directory / "locators.html").read_text(encoding="utf-8")
                self.assertIn("Failure", page)
                self.assertNotIn("secret failure", page)

    @patch.object(locators, "publish_locator", return_value=True)
    @patch.object(locators, "_build_locators", return_value=True)
    @patch.object(locators, "_trial_build_locators")
    @patch.object(locators, "_sweep_staged_locators")
    @patch.object(locators, "_parse_locator_config", return_value=([], {}, []))
    def test_locator_success_and_report_write_failure(self, parse, sweep, trial, build, publish):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            config = self.locator_config(directory)
            args = ["locators.py", "--config", str(SCRIPTS / "templates" / "config.yaml")]
            with patch.object(sys, "argv", args), \
                    patch.object(locators.yaml, "safe_load", return_value=config), \
                    contextlib.redirect_stderr(io.StringIO()):
                locators.main()
                page = (directory / "locators.html").read_text(encoding="utf-8")
                self.assertIn("Success", page)
                self.assertIn("Publish locator group", page)
                bad_path = directory / "file"
                bad_path.write_text("x")
                config["reporting"]["directory"] = str(bad_path)
                with self.assertRaises(OSError):
                    locators.main()

    @patch.object(vtpk, "publish_vtpk")
    @patch.object(vtpk, "get_gis", return_value=object())
    @patch.object(vtpk, "create_vtpk")
    @patch.object(vtpk, "create_tileindex")
    def test_vtpk_build_failure_stops_publish_and_reports_failure(
        self, index, build, login, publish
    ):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            args = [
                "vectortilepackages.py", "--config",
                str(SCRIPTS / "templates" / "config.yaml"), "--publish",
            ]
            with patch.object(sys, "argv", args), \
                    patch.object(vtpk.yaml, "safe_load", return_value=self.vtpk_config(directory)):
                build.side_effect = RuntimeError("private")
                with self.assertRaisesRegex(RuntimeError, "private"):
                    vtpk.main()
            publish.assert_not_called()
            page = (directory / "vtpks.html").read_text(encoding="utf-8")
            self.assertIn("Failure", page)
            self.assertIn("Build VTPK map", page)
            self.assertNotIn("private", page)

    @patch.object(vtpk, "publish_vtpk")
    @patch.object(vtpk, "get_gis", return_value=object())
    @patch.object(vtpk, "create_vtpk")
    @patch.object(vtpk, "create_tileindex")
    def test_vtpk_publish_mode_success(self, index, build, login, publish):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            args = [
                "vectortilepackages.py", "--config",
                str(SCRIPTS / "templates" / "config.yaml"), "--publish",
            ]
            with patch.object(sys, "argv", args), \
                    patch.object(vtpk.yaml, "safe_load", return_value=self.vtpk_config(directory)), \
                    contextlib.redirect_stdout(io.StringIO()):
                vtpk.main()
            publish.assert_called_once()
            page = (directory / "vtpks.html").read_text(encoding="utf-8")
            self.assertIn("Success", page)
            self.assertIn("build, publish", page)
            self.assertIn("Publish VTPK map", page)

    def test_publish_failure_is_not_swallowed(self):
        gis = MagicMock()
        item = MagicMock(spec=["publish"])
        item.publish.return_value = None
        gis.content.folders.get.return_value.add.return_value = item
        with contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(RuntimeError, "Failed to publish"):
            vtpk.publish_vtpk("existing", Path("test.vtpk"), "test", gis)

    @patch.object(vtpk.time, "sleep")
    @patch.object(vtpk, "replace_service_with_retry", return_value=False)
    def test_failed_service_replacement_is_reported(self, replace, sleep):
        gis = MagicMock()
        item = MagicMock(spec=["publish", "update"])
        item.update.return_value = True
        item.publish.return_value.id = "temporary"
        gis.content.folders.get.return_value.add.return_value = item
        gis.content.search.return_value = [object()]
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(RuntimeError, "replacement failed"):
            vtpk.publish_vtpk("existing", Path("test.vtpk"), "test", gis)
        replace.assert_called_once()

    @patch.object(vtpk.arcpy, "CreateVectorTileIndex_management", side_effect=RuntimeError("index failed"))
    @patch.object(vtpk.arcpy.mp, "ArcGISProject")
    def test_tile_index_failure_propagates(self, project, create):
        with self.assertRaisesRegex(RuntimeError, "index failed"):
            vtpk.create_tileindex(Path("project.aprx"), 0, Path("index"))

    def test_cleanup_false_delete_result_fails(self):
        gis = MagicMock()
        item = MagicMock(id="item", title="map.vtpk", type="Vector Tile Package")
        gis.content.search.return_value = [item]
        gis.content.get.return_value.delete.return_value = False
        with patch.object(vtpk, "_item_matches_targets", return_value=True), \
                self.assertRaisesRegex(RuntimeError, "Could not delete"):
            vtpk.hosted_file_cleanup("Vector Tile Package", gis, [{"name": "map"}])

    def test_cleanup_thread_failure_is_not_swallowed(self):
        def fail(_):
            raise RuntimeError("cleanup failed")

        with self.assertRaisesRegex(RuntimeError, "1 task"):
            vtpk.run_with_thread_pool([1], fail, "cleanup")


if __name__ == "__main__":
    unittest.main()
