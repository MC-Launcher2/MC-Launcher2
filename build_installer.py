# -*- coding: utf-8 -*-
"""Сборка установщика MC Launcher.

Создаёт:
  dist/MCLauncherSetup.exe      — установщик одним файлом (PyInstaller)
  dist/MC-Launcher-<ver>.zip    — архив лаунчера для установки по ссылке
  dist/payload.zip              — встроенный архив
  dist/release.json             — версия, sha256 и ссылка для обновлений

Запуск:  py build_installer.py
Если PyInstaller не установлен, EXE пропускается, а ZIP-архив всё равно
собирается: `py installer.py --url <ссылка>`.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
VERSION = "1.8.0"
APP_EXE_NAME = "MC Launcher.exe"

# Файлы, которые попадают в установленную версию и в релизный ZIP.
FILES = (
    "main.py", "ui.py", "core.py", "auth.py", "modrinth.py", "curseforge.py",
    "ai_builder.py",
    "shaders.py", "resourcepacks.py", "optimization.py", "mrpack.py",
    "backups.py", "integrity.py", "java_runtime.py", "crash.py", "instances.py",
    "game_settings.py", "updater.py", "ely_skin.py", "worlds.py",
    "icon.ico", "icon_64.png", "README.md",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compile_all() -> None:
    names = [name for name in FILES if name.endswith(".py")]
    names.append("installer.py")
    result = subprocess.run([sys.executable, "-m", "py_compile", *names],
                            cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit("Ошибка компиляции — сборка остановлена.")


def pyinstaller_available() -> bool:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        return False
    return True


def build_app_exe() -> Path | None:
    """Собирает самостоятельный MC Launcher.exe (без видимого Python)."""
    if not pyinstaller_available():
        return None
    out_dir = BUILD / "app"
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--windowed", "--name", "MC Launcher",
        "--icon", str(ROOT / "icon.ico"),
        "--add-data", "%s;." % (ROOT / "icon_64.png"),
        "--hidden-import", "PIL.Image",
        "--hidden-import", "PIL.ImageTk",
        "--distpath", str(out_dir),
        "--workpath", str(BUILD / "pyinstaller_app"),
        "--specpath", str(BUILD), str(ROOT / "main.py"),
    ]
    result = subprocess.run(command, cwd=str(ROOT))
    exe = out_dir / APP_EXE_NAME
    if result.returncode != 0 or not exe.is_file():
        raise SystemExit("PyInstaller не смог собрать %s." % APP_EXE_NAME)
    return exe


def make_payload(app_exe: Path | None = None) -> Path:
    payload_dir = BUILD / "payload"
    if payload_dir.exists():
        shutil.rmtree(payload_dir)
    payload_dir.mkdir(parents=True)
    for name in FILES:
        source = ROOT / name
        if not source.is_file():
            raise SystemExit("Нет обязательного файла: %s" % name)
        shutil.copy2(source, payload_dir / name)
    if app_exe is not None and app_exe.is_file():
        shutil.copy2(app_exe, payload_dir / APP_EXE_NAME)
    target = BUILD / "payload.zip"
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for path in sorted(payload_dir.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(payload_dir).as_posix())
    shutil.copy2(target, DIST / ("MC-Launcher-%s.zip" % VERSION))
    shutil.copy2(target, DIST / "payload.zip")
    return target


def release_json(payload: Path) -> None:
    data = {
        "name": "MC Launcher",
        "version": VERSION,
        "url": "MC-Launcher-%s.zip" % VERSION,
        "sha256": sha256(payload),
        "python_url": ("https://www.python.org/ftp/python/3.11.9/"
                       "python-3.11.9-amd64.exe"),
        "python_sha256": ("5ee42c4eee1e6b4464bb23722f90b45303f79442"
                          "df63083f05322f1785f5fdde"),
    }
    (DIST / "release.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def build_exe(payload: Path) -> Path:
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--windowed", "--name", "MCLauncherSetup",
        "--icon", str(ROOT / "icon.ico"),
        "--add-data", "%s;." % payload,
        "--add-data", "%s;." % (ROOT / "icon.ico"),
        "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD), str(ROOT / "installer.py"),
    ]
    result = subprocess.run(command, cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit("PyInstaller завершился с ошибкой.")
    return DIST / "MCLauncherSetup.exe"


def main() -> int:
    DIST.mkdir(exist_ok=True)
    BUILD.mkdir(exist_ok=True)
    compile_all()
    available = pyinstaller_available()
    app_exe = None
    if available:
        app_exe = build_app_exe()
        print("Лаунчер: %s (%.1f МБ)"
              % (app_exe, app_exe.stat().st_size / 1048576.0))
    else:
        print("PyInstaller не найден — MC Launcher.exe не собран, "
              "лаунчер будет запускаться через Python.")
    payload = make_payload(app_exe)
    release_json(payload)
    print("Архив лаунчера: %s (%.1f МБ)"
          % (DIST / ("MC-Launcher-%s.zip" % VERSION),
             payload.stat().st_size / 1048576.0))
    if not available:
        print("Установите: py -m pip install pyinstaller")
        return 0
    exe = build_exe(payload)
    print("Установщик: %s (%.1f МБ)"
          % (exe, exe.stat().st_size / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
