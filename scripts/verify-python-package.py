from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import tomllib
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath


def verify(archive: Path, python: Path, destination: Path, expected: str) -> None:
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError("Use a NEW extraction directory")
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        bad = []
        for entry in entries:
            name = PurePosixPath(entry.filename.replace("\\", "/"))
            parts = name.parts
            if (
                name.is_absolute()
                or ".." in parts
                or any(":" in part for part in parts)
                or any(
                    part in {".venv", ".git", ".local-data", "__pycache__"}
                    or part.endswith(".egg-info")
                    for part in parts
                )
                or name.suffix.lower()
                in {".db", ".db-wal", ".db-shm", ".ofbackup", ".pyc", ".pyo", ".log", ".exe"}
                or (len(parts) > 1 and parts[1] in {"attachments", "backups", "logs"})
            ):
                bad.append(entry.filename)
        if bad:
            raise ValueError(f"Unexpected archive entries: {bad}")
        if sum(entry.file_size for entry in entries) > 1024**3:
            raise ValueError("Archive exceeds verification size limit")
        roots = {PurePosixPath(entry.filename.replace("\\", "/")).parts[0] for entry in entries}
        if len(roots) != 1:
            raise ValueError("Expected one package root")
        root_name = roots.pop()
        if root_name != f"OfficeFlow-Python-{expected}":
            raise ValueError("Unexpected package version/root")
        names = {entry.filename.replace("\\", "/") for entry in entries}
        required = (
            "pyproject.toml",
            "requirements-runtime.lock",
            "setup-officeflow-python.cmd",
            "run-officeflow-python.cmd",
            "diagnose-officeflow-python.cmd",
            "scripts/diagnose_python_runtime.py",
            "scripts/setup_python_runtime.py",
            "packaging/windows/OfficeFlow-사용자안내.html",
            "src/officeflow/infrastructure/database/migrations/versions/0010_attachment_search.py",
            "src/officeflow/infrastructure/database/migrations/versions/0011_attachment_sort_order.py",
            "src/officeflow/infrastructure/database/migrations/versions/0012_attachment_observation.py",
            "src/officeflow/infrastructure/database/migrations/versions/0013_attachment_assets.py",
            "src/officeflow/infrastructure/database/migrations/versions/0014_task_history.py",
            "src/officeflow/infrastructure/database/migrations/versions/0015_task_snapshots.py",
            "src/officeflow/infrastructure/database/migrations/versions/0016_task_folder_links.py",
            "src/officeflow/infrastructure/database/migrations/versions/0017_completion_browse_index.py",
            "src/officeflow/infrastructure/database/migrations/versions/0018_folder_identity.py",
            "src/officeflow/application/task_snapshots.py",
            "src/officeflow/presentation/task_history_dialog.py",
            "src/officeflow/presentation/task_snapshot_dialog.py",
            "src/officeflow/presentation/attachment_search_page.py",
            "src/officeflow/domain/hourly_notification.py",
            "src/officeflow/application/hourly_notifications.py",
            "src/officeflow/presentation/hourly_notification_controller.py",
            "src/officeflow/presentation/hourly_notification_dialog.py",
            "src/officeflow/presentation/hourly_notification_settings.py",
            "src/officeflow/presentation/notification_coordinator.py",
            "src/officeflow/presentation/background.py",
            "src/officeflow/application/task_saving.py",
            "src/officeflow/application/reminder_preview.py",
            "src/officeflow/infrastructure/database/task_saving.py",
            "src/officeflow/presentation/reminder_settings.py",
            "src/officeflow/presentation/reminder_preview.py",
            "src/officeflow/presentation/dates.py",
            "src/officeflow/infrastructure/attachments/coordination.py",
            "src/officeflow/application/data_inspection.py",
            "src/officeflow/application/reminder_groups.py",
            "src/officeflow/bootstrap/diagnostics.py",
            "src/officeflow/infrastructure/backup_health.py",
            "src/officeflow/infrastructure/backup_files.py",
            "src/officeflow/infrastructure/data_inspection.py",
            "src/officeflow/presentation/backup_files_dialog.py",
            "src/officeflow/presentation/data_inspection.py",
            "src/officeflow/presentation/lookup_style.py",
            "src/officeflow/presentation/reminder_groups.py",
            "src/officeflow/application/folder_links.py",
            "src/officeflow/application/task_archive.py",
            "src/officeflow/application/image_attachments.py",
            "src/officeflow/infrastructure/exports/task_archive.py",
            "src/officeflow/presentation/folder_links.py",
            "src/officeflow/presentation/task_archive_dialog.py",
            "src/officeflow/presentation/image_attachments.py",
            "src/officeflow/presentation/attachment_thumbnails.py",
            "src/officeflow/presentation/input_controls.py",
            "src/officeflow/presentation/compact_labels.py",
            "src/officeflow/presentation/detail_widgets.py",
            "src/officeflow/presentation/attachment_browser.py",
            "src/officeflow/application/calendar_display.py",
            "src/officeflow/presentation/attachment_drop.py",
            "src/officeflow/presentation/attachment_import.py",
            "src/officeflow/presentation/image_failures.py",
            "src/officeflow/presentation/schedule_help.py",
            "src/officeflow/presentation/task_view_header.py",
        )
        if any(f"{root_name}/{name}" not in names for name in required):
            raise ValueError("Required runtime file missing")
        package.extractall(destination)
    root = destination / root_name
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    if project["project"]["version"] != expected:
        raise ValueError("Project metadata version differs")
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["QT_QPA_PLATFORM"] = "offscreen"
    environment["OFFICEFLOW_DATA_DIR"] = str(destination / "isolated-data")
    runtime_python = python.resolve()

    def run(*args: str) -> str:
        result = subprocess.run(
            [str(runtime_python), *args],
            cwd=root,
            env=environment,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=180,
            check=True,
        )
        print(result.stdout, end="")
        return result.stdout

    setup_arguments = [str(root / "scripts/setup_python_runtime.py")]
    if (root / "wheelhouse").is_dir():
        setup_arguments.extend(("--wheelhouse", str(root / "wheelhouse")))
    run(*setup_arguments)
    runtime_python = root / ".venv/Scripts/python.exe"
    imported = json.loads(
        run(
            "-c",
            "import json,officeflow; from importlib.metadata import version; print(json.dumps([officeflow.__version__,version('officeflow'),officeflow.__file__]))",
        )
    )
    if imported[:2] != [expected, expected] or not Path(imported[2]).resolve().is_relative_to(root):
        raise ValueError("Import did not use the extracted package")
    run(str(root / "scripts/diagnose_python_runtime.py"))
    run("-m", "officeflow.main", "--smoke-test")
    database = destination / "isolated-data" / "data" / "officeflow.db"
    with closing(sqlite3.connect(database)) as connection:
        assert (
            connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            == "0018_folder_identity"
        )
        assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM attachment_search").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM task_history").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM task_snapshots").fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    print(
        f"Python package {expected}: archive safety, fresh runtime import, diagnostics and smoke test passed"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify a Python release in an isolated existing runtime"
    )
    parser.add_argument("archive", type=Path)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    verify(args.archive, args.python, args.destination, args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
