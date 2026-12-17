"""Stable user-data discovery for installed and live-update builds.

Application updates must never replace or silently abandon an existing ledger.
The resolver therefore prefers an already existing database, remembers its
location after a successful open, and refuses to guess when multiple ledgers
are found.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Mapping


DATABASE_NAME = "wealth.sqlite3"
LOCATION_FILE_NAME = "data-location.txt"


class DataDirectoryError(OSError):
    pass


def _unique(paths):
    result = []
    seen = set()
    for path in paths:
        key = os.path.normcase(str(Path(path).resolve()))
        if key not in seen:
            seen.add(key)
            result.append(Path(path))
    return result


def packaged_data_candidates(environment: Mapping[str, str] | None = None, executable: Path | None = None):
    environment = environment or os.environ
    candidates = []
    for name in ("LOCALAPPDATA", "APPDATA"):
        if environment.get(name):
            candidates.append(Path(environment[name]) / "PrivateWealthManager" / "data")
    if environment.get("USERPROFILE"):
        candidates.append(Path(environment["USERPROFILE"]) / "Documents" / "PrivateWealthManager" / "data")

    executable = Path(executable or sys.executable).resolve()
    candidates.append(executable.parent / "data")

    # Older fallback builds could place data below a versioned application
    # directory. Scan sibling versions so installing a new version cannot make
    # that ledger appear to disappear.
    try:
        app_root = executable.parent.parent.parent
        if app_root.name.casefold() == "app" and app_root.is_dir():
            candidates.extend(app_root.glob("*/PrivateWealthManager/data"))
    except OSError:
        pass
    return _unique(candidates)


def _location_files(environment: Mapping[str, str]):
    explicit = environment.get("PWM_DATA_LOCATION_FILE")
    if explicit:
        return [Path(explicit)]
    files = []
    for name in ("APPDATA", "LOCALAPPDATA"):
        if environment.get(name):
            files.append(Path(environment[name]) / "PrivateWealthManager" / LOCATION_FILE_NAME)
    if environment.get("USERPROFILE"):
        files.append(Path(environment["USERPROFILE"]) / "Documents" / "PrivateWealthManager" / LOCATION_FILE_NAME)
    return _unique(files)


def _read_remembered_location(environment: Mapping[str, str]):
    for location_file in _location_files(environment):
        try:
            if location_file.is_file():
                value = location_file.read_text(encoding="utf-8").strip()
                if value:
                    return Path(value), location_file
        except OSError:
            continue
    return None, None


def _require_writable_directory(candidate: Path):
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / (".write-test-" + os.urandom(8).hex())
        probe.write_text("ok", encoding="ascii")
        probe.unlink()
        return candidate
    except OSError as error:
        raise DataDirectoryError(f"数据目录不可写：{candidate}: {error}") from error


def resolve_data_dir(packaged: bool, environment: Mapping[str, str] | None = None,
                     executable: Path | None = None, source_root: Path | None = None):
    environment = environment or os.environ
    override = environment.get("PWM_DATA_DIR")
    if override:
        return _require_writable_directory(Path(override))

    if not packaged:
        return _require_writable_directory(Path(source_root or Path(__file__).resolve().parents[2]) / "data")

    candidates = packaged_data_candidates(environment, executable)
    remembered, location_file = _read_remembered_location(environment)
    if remembered is not None:
        remembered_db = remembered / DATABASE_NAME
        if not remembered_db.is_file():
            raise DataDirectoryError(
                f"记录的数据账本不存在：{remembered_db}。为防止更新后创建空账本，程序已停止。"
                f"请恢复该文件，或删除位置记录 {location_file} 后重新选择。"
            )
        return _require_writable_directory(remembered)

    existing = [candidate for candidate in candidates if (candidate / DATABASE_NAME).is_file()]
    if len(existing) > 1:
        locations = " | ".join(str(path / DATABASE_NAME) for path in existing)
        raise DataDirectoryError(
            "发现多个核心数据库，无法安全判断应使用哪一个。程序未修改任何数据库。"
            f"请通过 PWM_DATA_DIR 明确指定：{locations}"
        )
    if existing:
        return _require_writable_directory(existing[0])

    failures = []
    for candidate in candidates:
        try:
            return _require_writable_directory(candidate)
        except DataDirectoryError as error:
            failures.append(str(error))
    raise DataDirectoryError("没有可写的数据目录：" + " | ".join(failures))


def remember_data_dir(data_dir: Path, environment: Mapping[str, str] | None = None):
    """Persist the successfully opened ledger location without touching ledger data."""
    environment = environment or os.environ
    data_dir = Path(data_dir).resolve()
    if not (data_dir / DATABASE_NAME).is_file():
        raise DataDirectoryError(f"核心数据库尚未创建，不能记录数据位置：{data_dir}")
    errors = []
    for location_file in _location_files(environment):
        try:
            location_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = location_file.with_name(location_file.name + ".tmp")
            temporary.write_text(str(data_dir), encoding="utf-8")
            os.replace(temporary, location_file)
            return location_file
        except OSError as error:
            errors.append(f"{location_file}: {error}")
    raise DataDirectoryError("无法保存数据目录位置：" + " | ".join(errors))
