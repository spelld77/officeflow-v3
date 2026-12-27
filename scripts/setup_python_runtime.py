"""Prepare the Windows runtime without installing command-line EXE launchers."""

from __future__ import annotations

import argparse
import base64
import configparser
import csv
import ensurepip
import hashlib
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import venv
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from uuid import uuid4

# Reviewed tools in the pinned Essentials wheel. Runtime DLLs, PYDs, plugins,
# translations, licenses and package metadata are retained.
QT_TOOLS = {
    f"PySide6/{name}.exe"
    for name in (
        "assistant",
        "designer",
        "linguist",
        "lrelease",
        "lupdate",
        "qmlcachegen",
        "qmlformat",
        "qmlimportscanner",
        "qmllint",
        "qmlls",
        "qmltyperegistrar",
        "rcc",
        "svgtoqml",
        "uic",
    )
}


def record_entry(name: str, content: bytes) -> tuple[str, str, int]:
    digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=")
    return name, "sha256=" + digest.decode("ascii"), len(content)


def record_bytes(files: list[tuple[str, str, int]], record: str) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerows(files)
    writer.writerow((record, "", ""))
    return output.getvalue().encode("utf-8")


def prepare_wheel(source: Path, target: Path) -> None:
    """Filter before extraction and rebuild RECORD for the distributed variant."""
    with (
        zipfile.ZipFile(source) as original,
        zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as prepared,
    ):
        names = original.namelist()
        records = [name for name in names if name.endswith(".dist-info/RECORD")]
        if len(records) != 1 or len(set(names)) != len(names):
            raise ValueError(f"라이브러리 명세를 확인하세요. {source.name}")
        record = records[0]
        originals = {
            row[0]: (row[1], row[2])
            for row in csv.reader(io.StringIO(original.read(record).decode("utf-8")))
        }
        installed: list[tuple[str, str, int]] = []
        for name in names:
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
                raise ValueError(f"라이브러리 경로를 확인하세요. {name}")
            if name.endswith("/") or name in {record, record + ".jws", record + ".p7s"}:
                continue
            content = original.read(name)
            expected_hash, expected_size = originals.get(name, ("", ""))
            if not expected_hash or expected_size != str(len(content)):
                raise ValueError(f"라이브러리 크기 명세가 일치하지 않습니다. {name}")
            algorithm, expected = expected_hash.split("=", 1)
            digest = base64.urlsafe_b64encode(hashlib.new(algorithm, content).digest())
            if digest.rstrip(b"=").decode("ascii") != expected:
                raise ValueError(f"라이브러리 내용이 명세와 일치하지 않습니다. {name}")
            if (
                len(path.parts) >= 3
                and path.parts[0].endswith(".data")
                and path.parts[1] == "scripts"
            ):
                continue
            if path.suffix.casefold() == ".exe":
                if source.name.lower().startswith("pyside6_essentials-") and name in QT_TOOLS:
                    continue
                raise ValueError(f"새 실행 파일의 필요성을 확인해야 합니다. {source.name} / {name}")
            if name.endswith(".dist-info/entry_points.txt"):
                entries = configparser.ConfigParser(interpolation=None)
                # ConfigParser supports this override to preserve plugin names.
                entries.optionxform = str  # type: ignore[method-assign, assignment]
                entries.read_string(content.decode("utf-8"))
                entries.remove_section("console_scripts")
                entries.remove_section("gui_scripts")
                output = io.StringIO()
                entries.write(output)
                content = output.getvalue().encode("utf-8")
            prepared.writestr(name, content)
            installed.append(record_entry(name, content))
        prepared.writestr(record, record_bytes(installed, record))


def pip_environment() -> dict[str, str]:
    # Run Python's bundled pip directly from its wheel. ensurepip is never run,
    # so pip.exe and pip's own bundled launcher executables are never extracted.
    bundled = Path(ensurepip.__file__).parent / "_bundled"
    wheel = next(bundled.glob("pip-*.whl"), None)
    if wheel is None:
        raise RuntimeError("공식 Python 3.12의 기본 설치 라이브러리를 찾지 못했습니다.")
    environment = os.environ.copy()
    for name in ("PYTHONHOME", "PIP_TARGET", "PIP_PREFIX", "PIP_ROOT", "PIP_USER"):
        environment.pop(name, None)
    environment["PYTHONPATH"] = str(wheel)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    return environment


def prepare_wheels(root: Path, destination: Path, wheelhouse: Path | None) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".wheel-download-", dir=destination.parent) as name:
        raw = Path(name)
        arguments = [
            sys.executable,
            "-m",
            "pip",
            "--disable-pip-version-check",
            "download",
            "--no-deps",
            "--only-binary=:all:",
            "--dest",
            str(raw),
            "-r",
            str(root / "requirements-runtime.lock"),
        ]
        if wheelhouse is not None:
            arguments.extend(("--no-index", "--find-links", str(wheelhouse)))
        subprocess.run(arguments, env=pip_environment(), check=True)
        for wheel in sorted(raw.glob("*.whl")):
            prepare_wheel(wheel, destination / wheel.name)


def application_wheel(root: Path, directory: Path) -> Path:
    """Link sources without the development project's console entry points."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    metadata_dir = f"officeflow-{version}.dist-info"
    metadata = [
        "Metadata-Version: 2.1",
        "Name: officeflow",
        f"Version: {version}",
        f"Requires-Python: {project['requires-python']}",
        *(f"Requires-Dist: {dependency}" for dependency in project["dependencies"]),
        "",
        "",
    ]
    files = {
        # Python 3.12 reads .pth with the Windows locale encoding. An ASCII
        # escaped path also works for Korean folders and Windows autostart.
        "officeflow-source.pth": (f"import sys; sys.path.append({str(root / 'src')!a})\n").encode(
            "ascii"
        ),
        f"{metadata_dir}/METADATA": "\n".join(metadata).encode("utf-8"),
        f"{metadata_dir}/WHEEL": b"Wheel-Version: 1.0\nGenerator: officeflow-runtime\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    target = directory / f"officeflow-{version}-py3-none-any.whl"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as wheel:
        for name, content in files.items():
            wheel.writestr(name, content)
        record = f"{metadata_dir}/RECORD"
        wheel.writestr(
            record,
            record_bytes([record_entry(name, content) for name, content in files.items()], record),
        )
    return target


def runtime_executables(runtime: Path) -> None:
    expected = {"Scripts/python.exe", "Scripts/pythonw.exe"}
    actual = {
        path.relative_to(runtime).as_posix()
        for path in runtime.rglob("*")
        if path.suffix.lower() == ".exe"
    }
    if actual != expected:
        raise RuntimeError(f"실행 환경의 EXE 구성을 확인하세요. {sorted(actual)}")


def verify_runtime(root: Path, runtime: Path, data: Path) -> None:
    runtime_executables(runtime)
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    environment["PYTHONNOUSERSITE"] = "1"
    environment["PYTHONUTF8"] = "1"
    environment["OFFICEFLOW_DATA_DIR"] = str(data)
    environment["QT_QPA_PLATFORM"] = "offscreen"
    python = runtime / "Scripts/python.exe"
    dependency_environment = environment.copy()
    dependency_environment["PYTHONPATH"] = pip_environment()["PYTHONPATH"]
    subprocess.run(
        [str(python), "-m", "pip", "--disable-pip-version-check", "check"],
        cwd=root,
        env=dependency_environment,
        check=True,
        timeout=30,
    )
    for arguments in (
        [str(root / "scripts/diagnose_python_runtime.py")],
        ["-m", "officeflow.main", "--smoke-test"],
    ):
        subprocess.run(
            [str(python), *arguments], cwd=root, env=environment, check=True, timeout=180
        )


def replace_runtime(root: Path, staged: Path, work: Path) -> None:
    """Recreate at the final path; venvs and their interpreter paths aren't moved."""
    target = root / ".venv"
    # Keep recovery outside TemporaryDirectory, even if a locked file prevents
    # removal of a failed new runtime during rollback.
    previous = root / f".venv-previous-{uuid4().hex}"
    if target.is_symlink() or target.is_junction():
        raise ValueError("연결된 .venv 폴더는 교체할 수 없습니다.")
    had_previous = target.exists()
    if had_previous:
        if not (target / "pyvenv.cfg").is_file():
            raise ValueError("기존 .venv가 Python 실행 환경인지 확인하세요.")
        target.rename(previous)
    try:
        venv.EnvBuilder(with_pip=False).create(target)
        site = target / "Lib/site-packages"
        site.rmdir()
        (staged / "Lib/site-packages").rename(site)
        verify_runtime(root, target, work / "final-smoke")
    except BaseException:
        try:
            if target.exists():
                shutil.rmtree(target)
            if had_previous:
                previous.rename(target)
        except OSError as error:
            raise RuntimeError(
                f"이전 실행 환경을 복구하려면 이 폴더를 확인하세요. {previous}"
            ) from error
        raise
    if had_previous:
        try:
            shutil.rmtree(previous)
        except OSError as error:
            raise RuntimeError(
                f"새 환경은 준비됐지만 이전 환경을 정리하지 못했습니다. OfficeFlow 종료 후 이 폴더를 확인하세요. {previous}"
            ) from error


@contextmanager
def setup_lock(root: Path) -> Iterator[None]:
    import msvcrt

    # Keep a stable lock file. Removing it would allow overlapping locks on
    # different file objects when two setup processes start together.
    with (root / ".officeflow-setup.lock").open("a+b") as stream:
        try:
            if os.fstat(stream.fileno()).st_size == 0:
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError("다른 OfficeFlow 설치가 진행 중입니다.") from error
        try:
            yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def setup(root: Path, wheelhouse: Path | None) -> None:
    with (
        setup_lock(root),
        tempfile.TemporaryDirectory(prefix=".officeflow-setup-", dir=root) as name,
    ):
        work = Path(name)
        wheels = work / "wheels"
        print("[1/4] 필요한 라이브러리를 준비합니다.", flush=True)
        prepare_wheels(root, wheels, wheelhouse)
        application_wheel(root, wheels)
        print("[2/4] Python 실행 환경을 구성합니다.", flush=True)
        staged = work / "runtime"
        venv.EnvBuilder(with_pip=False).create(staged)
        subprocess.run(
            [
                str(staged / "Scripts/python.exe"),
                "-m",
                "pip",
                "--disable-pip-version-check",
                "install",
                "--no-index",
                "--no-deps",
                "--no-compile",
                *(str(path) for path in sorted(wheels.glob("*.whl"))),
            ],
            env=pip_environment(),
            check=True,
        )
        print("[3/4] 임시 데이터로 실행을 점검합니다.", flush=True)
        verify_runtime(root, staged, work / "staged-smoke")
        print("[4/4] 준비된 실행 환경을 적용합니다.", flush=True)
        replace_runtime(root, staged, work)
    print("[완료] 필요한 EXE 2개와 실행 라이브러리를 준비했습니다.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--prepare-wheels", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if os.name != "nt" or sys.version_info[:2] != (3, 12) or struct.calcsize("P") != 8:
        parser.error("Windows용 Python 3.12 64비트가 필요합니다.")
    try:
        wheelhouse = args.wheelhouse.resolve() if args.wheelhouse is not None else None
        if args.prepare_wheels is not None:
            prepare_wheels(root, args.prepare_wheels.resolve(), wheelhouse)
        else:
            setup(root, wheelhouse)
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
    ) as error:
        print(f"[오류] 실행 환경을 준비하지 못했습니다. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
