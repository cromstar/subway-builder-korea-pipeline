import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from pipeline.package_contract import (
    NUMERIC_VERSION_PATTERN,
    PackageContractError,
    audit_flat_zip,
    package_sha256,
    validate_numeric_version,
    write_flat_package_zip,
)


class PackageContractTests(unittest.TestCase):
    def test_numeric_versions_are_accepted(self):
        self.assertEqual(NUMERIC_VERSION_PATTERN, r"^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){1,2}$")
        for version in ("0.1", "0.1.0", "1.0", "1.2.3", "12.3.4", "12.34.56"):
            self.assertEqual(validate_numeric_version(version), version)

    def test_non_numeric_versions_fail_closed(self):
        for version in (
            "1", "v1.2.3", "1.2.3-rc1", "1.2.3beta", "1a2", "1-2", "1_2",
            "1/2", "1 2", "1.2a3", "01.2", "1.02", "1.2.03", "1.2.3.4",
            "0.0.0-smoke-stage0-2",
        ):
            with self.assertRaisesRegex(PackageContractError, "INVALID_CONFIG_VERSION"):
                validate_numeric_version(version)

    def _package(self, root: Path, *, version: str = "1.0.0") -> Path:
        package = root / "package"; package.mkdir()
        (package / "config.json").write_text(json.dumps({"version": version}), encoding="utf-8")
        (package / "demand_data.json.gz").write_bytes(b"demand")
        (package / "CITY.pmtiles").write_bytes(b"tiles")
        return package

    def test_flat_archive_is_deterministic_and_preserves_direct_names(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); package = self._package(root)
            first, second = root / "first.zip", root / "second.zip"
            expected = ("CITY.pmtiles", "config.json", "demand_data.json.gz")
            self.assertEqual(write_flat_package_zip(package, first), expected)
            self.assertEqual(write_flat_package_zip(package, second), expected)
            self.assertEqual(audit_flat_zip(first), expected)
            self.assertEqual(package_sha256(first), package_sha256(second))

    def test_nested_package_directory_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); package = self._package(root); (package / "data").mkdir()
            with self.assertRaisesRegex(PackageContractError, "PACKAGE_DIRECTORY_MUST_BE_FLAT"):
                write_flat_package_zip(package, root / "package.zip")

    def test_invalid_archive_config_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "invalid-version.zip"
            with zipfile.ZipFile(archive, "w") as output:
                output.writestr("config.json", json.dumps({"version": "0.1.0-rc1"}))
            with self.assertRaisesRegex(PackageContractError, "INVALID_CONFIG_VERSION"):
                audit_flat_zip(archive)

    def test_wrapper_data_tiles_and_unsafe_members_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("wrapper/config.json", "data/config.json", "tiles/CITY.pmtiles", "./config.json", "../config.json", "/config.json"):
                archive = root / (str(abs(hash(name))) + ".zip")
                with zipfile.ZipFile(archive, "w") as output:
                    output.writestr(name, b"x")
                with self.assertRaises(PackageContractError):
                    audit_flat_zip(archive)
