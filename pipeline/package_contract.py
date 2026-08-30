"""City-independent release and smoke-package contracts."""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path, PurePosixPath


NUMERIC_VERSION_PATTERN = r"^(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){1,2}$"


class PackageContractError(ValueError):
    pass


def validate_numeric_version(version: object) -> str:
    if not isinstance(version, str) or re.fullmatch(NUMERIC_VERSION_PATTERN, version) is None:
        raise PackageContractError("INVALID_CONFIG_VERSION")
    return version


def validate_config_version(config: dict) -> str:
    if not isinstance(config, dict):
        raise PackageContractError("INVALID_CONFIG")
    return validate_numeric_version(config.get("version"))


def _validate_member_name(name: str) -> str:
    if not isinstance(name, str) or not name or "/" in name or "\\" in name:
        raise PackageContractError("INVALID_ZIP_MEMBER_PATH")
    path = PurePosixPath(name)
    if name.endswith("/") or path.is_absolute() or len(path.parts) != 1 or path.parts[0] in {"", ".", ".."}:
        raise PackageContractError("ZIP_MUST_HAVE_FLAT_ROOT")
    return name


def validate_flat_member_names(names: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    validated = tuple(_validate_member_name(name) for name in names)
    if len(set(validated)) != len(validated):
        raise PackageContractError("DUPLICATE_ZIP_MEMBER")
    return tuple(sorted(validated))


def audit_flat_zip(path: Path) -> tuple[str, ...]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = [entry.filename for entry in archive.infolist()]
            members = validate_flat_member_names(names)
            try:
                config = json.loads(archive.read("config.json").decode("utf-8"))
            except KeyError as error:
                raise PackageContractError("CONFIG_JSON_REQUIRED") from error
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise PackageContractError("INVALID_CONFIG") from error
            validate_config_version(config)
            if archive.testzip() is not None:
                raise PackageContractError("ZIP_CRC_FAILURE")
    except zipfile.BadZipFile as error:
        raise PackageContractError("INVALID_ZIP") from error
    return members


def write_flat_package_zip(package_directory: Path, target: Path) -> tuple[str, ...]:
    """Write a deterministic root-only ZIP from one directory of package files."""
    if not package_directory.is_dir():
        raise PackageContractError("PACKAGE_DIRECTORY_REQUIRED")
    items = sorted(package_directory.iterdir(), key=lambda item: item.name)
    if any(not item.is_file() for item in items):
        raise PackageContractError("PACKAGE_DIRECTORY_MUST_BE_FLAT")
    names = validate_flat_member_names([item.name for item in items])
    by_name = {item.name: item for item in items}
    try:
        config = json.loads(by_name["config.json"].read_text(encoding="utf-8"))
    except KeyError as error:
        raise PackageContractError("CONFIG_JSON_REQUIRED") from error
    except json.JSONDecodeError as error:
        raise PackageContractError("INVALID_CONFIG") from error
    validate_config_version(config)
    with zipfile.ZipFile(target, "w", allowZip64=True) as archive:
        for name in names:
            source = by_name[name]
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED if source.suffix in {".gz", ".pmtiles"} else zipfile.ZIP_DEFLATED
            archive.writestr(info, source.read_bytes())
    if audit_flat_zip(target) != names:
        raise PackageContractError("ZIP_VALIDATION_MISMATCH")
    return names


def package_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
