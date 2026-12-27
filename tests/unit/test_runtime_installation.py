"""Regressions for runtime-only installs and safe environment replacement."""

from __future__ import annotations

import base64
import configparser
import csv
import hashlib
import io
import os
import runpy
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = runpy.run_path(str(ROOT / "scripts/setup_python_runtime.py"))


def wheel(tmp_path: Path, *, extra: dict[str, bytes] | None = None) -> Path:
    name = "pyside6_essentials-6.11.2.dist-info"
    files = {
        "PySide6/QtCore.pyd": b"required module",
        "PySide6/Qt6Core.dll": b"required library",
        "PySide6/plugins/imageformats/qwebp.dll": b"required codec",
        "PySide6/designer.exe": b"unused tool",
        "PySide6/uic.exe": b"unused tool",
        f"{name}/licenses/LICENSE": b"license contents",
        f"{name}/METADATA": b"Name: PySide6-Essentials\nVersion: 6.11.2\n",
        f"{name}/entry_points.txt": (
            b"[console_scripts]\npyside6-designer=PySide6.tools:designer\n"
            b"[gui_scripts]\nunused=PySide6.tools:designer\n"
            b"[plugins]\nkept=PySide6.plugin:main\n"
        ),
        "pyside6_essentials-6.11.2.data/scripts/unused.exe": b"command wrapper",
    }
    files.update(extra or {})
    target = tmp_path / "pyside6_essentials-6.11.2-py3-none-any.whl"
    record = f"{name}/RECORD"
    with zipfile.ZipFile(target, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
        archive.writestr(
            record,
            HELPER["record_bytes"](
                [HELPER["record_entry"](path, content) for path, content in files.items()], record
            ),
        )
    return target


def test_wheel_excludes_executables_before_install_and_preserves_runtime_and_license(tmp_path):
    source = wheel(tmp_path)
    prepared = tmp_path / "prepared.whl"
    HELPER["prepare_wheel"](source, prepared)
    with zipfile.ZipFile(prepared) as archive:
        assert not any(path.lower().endswith(".exe") for path in archive.namelist())
        assert archive.read("PySide6/QtCore.pyd") == b"required module"
        assert archive.read("PySide6/Qt6Core.dll") == b"required library"
        assert archive.read("PySide6/plugins/imageformats/qwebp.dll") == b"required codec"
        metadata = "pyside6_essentials-6.11.2.dist-info"
        assert archive.read(f"{metadata}/licenses/LICENSE") == b"license contents"
        entries = configparser.ConfigParser()
        entries.read_string(archive.read(f"{metadata}/entry_points.txt").decode())
        assert entries.sections() == ["plugins"]
        assert entries["plugins"]["kept"] == "PySide6.plugin:main"
        rows = list(csv.reader(io.StringIO(archive.read(f"{metadata}/RECORD").decode())))
        assert {row[0] for row in rows} == set(archive.namelist())
        for path, digest, size in rows[:-1]:
            content = archive.read(path)
            assert len(content) == int(size)
            actual = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=")
            assert digest == "sha256=" + actual.decode()


def test_unreviewed_executable_stops_setup_instead_of_removing_possible_runtime(tmp_path):
    source = wheel(tmp_path, extra={"PySide6/new-runtime-helper.exe": b"unknown"})
    with pytest.raises(ValueError, match="new-runtime-helper"):
        HELPER["prepare_wheel"](source, tmp_path / "prepared.whl")


def test_modified_input_wheel_is_rejected(tmp_path):
    source = wheel(tmp_path)
    with zipfile.ZipFile(source) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files["PySide6/QtCore.pyd"] = b"altered content"
    with zipfile.ZipFile(source, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    with pytest.raises(ValueError, match="명세"):
        HELPER["prepare_wheel"](source, tmp_path / "prepared.whl")


def test_source_link_has_version_metadata_without_console_launchers(tmp_path):
    path = HELPER["application_wheel"](ROOT, tmp_path)
    with zipfile.ZipFile(path) as archive:
        assert ascii(str(ROOT / "src")) in archive.read("officeflow-source.pth").decode()
        assert not any(name.endswith("entry_points.txt") for name in archive.namelist())
        metadata = next(name for name in archive.namelist() if name.endswith("/METADATA"))
        assert "Requires-Dist: PySide6-Essentials" in archive.read(metadata).decode()


def test_source_link_supports_korean_folders_without_utf8_mode(tmp_path):
    root = tmp_path / "한글 폴더"
    root.mkdir()
    (root / "src").mkdir()
    (root / "pyproject.toml").write_bytes((ROOT / "pyproject.toml").read_bytes())
    target = HELPER["application_wheel"](root, tmp_path)
    site = tmp_path / "site"
    site.mkdir()
    with zipfile.ZipFile(target) as wheel:
        content = wheel.read("officeflow-source.pth")
    assert content.isascii()
    (site / "officeflow-source.pth").write_bytes(content)
    environment = {**os.environ, "PYTHONUTF8": "0"}
    subprocess.run(
        [
            sys.executable,
            "-c",
            f"import site,sys; site.addsitedir({str(site)!r}); assert {str(root / 'src')!r} in sys.path",
        ],
        env=environment,
        check=True,
        timeout=10,
    )


def test_only_required_interpreters_pass_runtime_inventory(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    for name in ("python.exe", "pythonw.exe"):
        (scripts / name).write_bytes(b"interpreter")
    HELPER["runtime_executables"](tmp_path)
    (scripts / "officeflow.exe").write_bytes(b"unnecessary")
    with pytest.raises(RuntimeError, match=r"officeflow\.exe"):
        HELPER["runtime_executables"](tmp_path)


def test_failed_final_validation_restores_existing_environment_and_keeps_user_files(
    tmp_path, monkeypatch
):
    previous = tmp_path / ".venv"
    previous.mkdir()
    (previous / "pyvenv.cfg").write_text("old runtime")
    (previous / "old-file.txt").write_text("preserved")
    user_data = tmp_path / "personal.txt"
    user_data.write_text("user file")
    staged = tmp_path / "staged"
    (staged / "Lib/site-packages").mkdir(parents=True)
    (staged / "Lib/site-packages/new.txt").write_text("new")

    def create(_builder, path):
        (path / "Lib/site-packages").mkdir(parents=True)

    def fail(*_args):
        raise RuntimeError("synthetic validation failure")

    function = HELPER["replace_runtime"]
    monkeypatch.setattr(HELPER["venv"].EnvBuilder, "create", create)
    monkeypatch.setitem(function.__globals__, "verify_runtime", fail)
    with pytest.raises(RuntimeError, match="synthetic"):
        function(tmp_path, staged, tmp_path)
    assert (previous / "old-file.txt").read_text() == "preserved"
    assert user_data.read_text() == "user file"
    assert not list(tmp_path.glob(".venv-previous-*"))


def test_rollback_failure_keeps_previous_environment_outside_temporary_work(tmp_path, monkeypatch):
    previous = tmp_path / ".venv"
    previous.mkdir()
    (previous / "pyvenv.cfg").write_text("old runtime")
    (previous / "old-file.txt").write_text("preserved")
    staged = tmp_path / "work/staged"
    (staged / "Lib/site-packages").mkdir(parents=True)

    def create(_builder, path):
        path.mkdir()
        raise OSError("synthetic create failure")

    def locked(_path):
        raise PermissionError("locked")

    function = HELPER["replace_runtime"]
    monkeypatch.setattr(HELPER["venv"].EnvBuilder, "create", create)
    monkeypatch.setattr(HELPER["shutil"], "rmtree", locked)
    with pytest.raises(RuntimeError, match="이전 실행 환경"):
        function(tmp_path, staged, tmp_path / "work")
    saved = list(tmp_path.glob(".venv-previous-*"))
    assert len(saved) == 1
    assert (saved[0] / "old-file.txt").read_text() == "preserved"


def test_simultaneous_setup_is_rejected(tmp_path):
    with (
        HELPER["setup_lock"](tmp_path),
        pytest.raises(RuntimeError, match="진행 중"),
        HELPER["setup_lock"](tmp_path),
    ):
        pytest.fail("a second setup acquired the same runtime")
