# -*- coding: utf-8 -*-
"""Установщик MC Launcher.

Умеет ставить лаунчер из встроенного архива (payload.zip), из папки с
исходниками или скачивать готовый архив по ссылке. Если Python с tkinter
не найден, установщик предлагает скачать официальный Python и ставит его
локально, не трогая системные настройки.

Обычный запуск:      py installer.py
Тихая установка:     py installer.py --silent --dir "%LOCALAPPDATA%\\MC Launcher"
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "MC Launcher"
APP_EXE_NAME = "MC Launcher.exe"
APP_VERSION = "1.8.0"
PAYLOAD_NAME = "payload.zip"
RELEASE_NAME = "release.json"
LAUNCHER_FILES = (
    "main.py", "ui.py", "core.py", "auth.py", "modrinth.py", "curseforge.py",
    "ai_builder.py", "shaders.py", "resourcepacks.py", "optimization.py",
    "mrpack.py", "backups.py", "integrity.py", "java_runtime.py", "crash.py",
    "instances.py", "game_settings.py", "updater.py", "ely_skin.py",
    "worlds.py",
    "icon.ico", "icon_64.png", "README.md",
)
PYTHON_VERSION = "3.11.9"
PYTHON_URL = ("https://www.python.org/ftp/python/%s/"
              "python-%s-amd64.exe" % (PYTHON_VERSION, PYTHON_VERSION))
PYTHON_SHA256 = \
    "5ee42c4eee1e6b4464bb23722f90b45303f79442df63083f05322f1785f5fdde"
PYTHON_TAG = "Python" + "".join(PYTHON_VERSION.split(".")[:2])
USER_AGENT = "MC-Launcher-Installer/%s" % APP_VERSION
FROZEN = bool(getattr(sys, "frozen", False))
BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


class InstallError(Exception):
    pass


# ------------------------------------------------------------------ утилиты --
def app_dir() -> Path:
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") \
        or str(Path.home())
    return Path(base) / APP_NAME


def read_release() -> dict:
    for folder in (app_dir(), BASE_DIR):
        path = folder / RELEASE_NAME
        if path.is_file():
            try:
                data = json.loads(path.read_text("utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, ValueError):
                pass
    return {}


def release_url() -> str:
    value = str(read_release().get("url") or "").strip()
    if value.lower().startswith(("http://", "https://")):
        return value
    # Относительное имя архива в release.json (для автообновления) не
    # является ссылкой для скачивания: установщик берёт встроенный архив.
    return ""


def payload_candidates() -> list:
    result = [BASE_DIR / PAYLOAD_NAME, app_dir() / PAYLOAD_NAME]
    return [path for path in result if path.is_file()]


def local_source_dir() -> Path | None:
    folder = app_dir()
    if not FROZEN and (folder / "main.py").is_file():
        return folder
    return None


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> int:
    target = target.resolve()
    count = 0
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if not parts or name.startswith("/") or ".." in parts:
            raise InstallError("Недопустимый путь в архиве: %s" % name)
        relative = "/".join(parts)
        if relative == "config.json" or relative.startswith("__pycache__/"):
            continue
        dest = (target / relative).resolve()
        if dest != target and target not in dest.parents:
            raise InstallError("Недопустимый путь в архиве: %s" % name)
        if info.is_dir() or name.endswith("/"):
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, open(dest, "wb") as handle:
            shutil.copyfileobj(source, handle, 1 << 18)
        count += 1
    return count


def _copy_sources(source: Path, target: Path) -> int:
    count = 0
    for name in LAUNCHER_FILES:
        origin = source / name
        if not origin.is_file():
            raise InstallError("В папке установки нет файла %s" % name)
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, dest)
        count += 1
    return count


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path, expected: str = "",
              progress=None, log=None) -> None:
    if not url.lower().startswith(("https://", "http://")):
        raise InstallError("Неподдерживаемая ссылка: %s" % url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, \
                open(temporary, "wb") as handle:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(1 << 18)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if expected:
            actual = _sha256(temporary)
            if actual.lower() != expected.lower():
                raise InstallError("Контрольная сумма не совпала: %s"
                                   % dest.name)
        os.replace(str(temporary), str(dest))
    except InstallError:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    except Exception as exc:  # noqa: BLE001
        try:
            temporary.unlink()
        except OSError:
            pass
        raise InstallError("Не удалось скачать %s: %s" % (url, exc)) from exc
    if log:
        log("Скачано: %s (%.1f МБ)" % (dest.name, dest.stat().st_size / 1048576))


# -------------------------------------------------------------------- python --
def _works(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    try:
        result = subprocess.run(
            [path, "-c", "import sys, tkinter; print(sys.version_info[:2])"],
            capture_output=True, text=True, timeout=25,
            creationflags=_no_window())
        return result.returncode == 0 and "(3, " in result.stdout
    except Exception:  # noqa: BLE001
        return False


def _no_window() -> int:
    return 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW


def _query_python(command: list) -> str:
    try:
        result = subprocess.run(
            command + ["-c", "import sys, tkinter; print(sys.executable)"],
            capture_output=True, text=True, timeout=30,
            creationflags=_no_window())
        if result.returncode == 0:
            path = result.stdout.strip().splitlines()[-1].strip()
            if _works(path):
                return path
    except Exception:  # noqa: BLE001
        pass
    return ""


def find_python(install_dir: Path, override: str = "") -> str:
    candidates = []
    if override:
        candidates.append(override)
    env = os.environ.get("MC_PYTHON", "")
    if env:
        candidates.append(env)
    candidates.append(str(install_dir / "runtime" / PYTHON_TAG
                         / "python.exe"))
    for name in ("py", "python"):
        path = shutil.which(name)
        if path:
            candidates.append(path)
    for path in candidates:
        if not path:
            continue
        if path.lower().endswith(("py.exe", "py")):
            found = _query_python([path, "-3"])
            if found:
                return found
            found = _query_python([path])
            if found:
                return found
        elif _works(path):
            return path
    return ""


def install_python(install_dir: Path, release: dict, log=None,
                   progress=None) -> str:
    runtime = install_dir / "runtime" / PYTHON_TAG
    python = runtime / "python.exe"
    if _works(str(python)):
        return str(python)
    url = str(release.get("python_url") or PYTHON_URL)
    digest = str(release.get("python_sha256") or PYTHON_SHA256)
    if log:
        log("Python не найден — скачиваю Python %s…" % PYTHON_VERSION)
    installer = Path(tempfile.gettempdir()) / \
        ("mc-launcher-python-%s.exe" % PYTHON_VERSION)
    _download(url, installer, digest, progress=progress, log=log)
    runtime.mkdir(parents=True, exist_ok=True)
    if log:
        log("Устанавливаю Python в %s…" % runtime)
    command = [
        str(installer), "/quiet", "InstallAllUsers=0", "PrependPath=0",
        "Include_launcher=0", "Include_test=0", "Include_doc=0",
        "Include_tcltk=1", "Include_pip=1", "TargetDir=%s" % runtime,
    ]
    try:
        code = subprocess.run(command, timeout=900,
                              creationflags=_no_window()).returncode
    except Exception as exc:  # noqa: BLE001
        raise InstallError("Не удалось запустить установщик Python: %s"
                           % exc) from exc
    finally:
        try:
            installer.unlink()
        except OSError:
            pass
    if code != 0 or not python.is_file():
        raise InstallError(
            "Python не установился (код %s). Установите Python 3.8+ с "
            "python.org вручную и запустите установщик снова." % code)
    if not _works(str(python)):
        raise InstallError("В установленном Python нет tkinter.")
    return str(python)


# ------------------------------------------------------------------ установка --
def _shortcut_script(install_dir: Path, python: str,
                     desktop: bool, start_menu: bool) -> str:
    app_exe = install_dir / APP_EXE_NAME
    if app_exe.is_file():
        target = app_exe
        arguments = ""
        icon = app_exe
    else:
        pythonw = Path(python).with_name("pythonw.exe") if python else Path("")
        target = pythonw if pythonw.is_file() else Path(python) if python else Path("")
        arguments = "main.py"
        icon = install_dir / "icon.ico"
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$ws = New-Object -ComObject WScript.Shell",
    ]

    def add(path_expr: str) -> None:
        lines.extend([
            "$sc = $ws.CreateShortcut(%s)" % path_expr,
            "$sc.TargetPath = '%s'" % str(target).replace("'", "''"),
            "$sc.Arguments = '%s'" % arguments,
            "$sc.WorkingDirectory = '%s'" % str(install_dir).replace("'", "''"),
            "$sc.IconLocation = '%s'" % str(icon).replace("'", "''"),
            "$sc.Description = '%s'" % APP_NAME,
            "$sc.Save()",
        ])

    if desktop:
        add("[Environment]::GetFolderPath('Desktop') + '\\%s.lnk'" % APP_NAME)
    if start_menu:
        add("[Environment]::GetFolderPath('Programs') + '\\%s.lnk'" % APP_NAME)
    return "\n".join(lines)


def create_shortcuts(install_dir: Path, python: str, desktop: bool,
                     start_menu: bool, log=None) -> None:
    if not (desktop or start_menu):
        return
    script = _shortcut_script(install_dir, python, desktop, start_menu)
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", script],
            capture_output=True, text=True, timeout=60,
            creationflags=_no_window())
        if log:
            log("Ярлыки созданы.")
    except Exception as exc:  # noqa: BLE001 - не критично для установки
        if log:
            log("Не удалось создать ярлыки: %s" % exc)


def _prepare_payload(source: str, url: str, release: dict,
                     temp_root: Path, log=None, progress=None,
                     payload: Path | None = None) -> Path:
    stage = temp_root / "stage"
    stage.mkdir(parents=True, exist_ok=True)
    if payload is not None:
        if payload.is_dir():
            count = _copy_sources(payload, stage)
        else:
            try:
                with zipfile.ZipFile(payload) as archive:
                    count = _safe_extract(archive, stage)
            except zipfile.BadZipFile as exc:
                raise InstallError("Локальный архив повреждён: %s"
                                   % exc) from exc
        if log:
            log("Подготовлено файлов: %d" % count)
    elif source == "download":
        archive_path = temp_root / "launcher.zip"
        _download(url, archive_path,
                  str(release.get("sha256") or ""),
                  progress=progress, log=log)
        try:
            with zipfile.ZipFile(archive_path) as archive:
                count = _safe_extract(archive, stage)
        except zipfile.BadZipFile as exc:
            raise InstallError("Скачанный архив повреждён: %s" % exc) from exc
        if log:
            log("Распаковано файлов: %d" % count)
    else:
        candidates = payload_candidates()
        if candidates:
            try:
                with zipfile.ZipFile(candidates[0]) as archive:
                    count = _safe_extract(archive, stage)
            except zipfile.BadZipFile as exc:
                raise InstallError("Встроенный архив повреждён: %s"
                                   % exc) from exc
            if log:
                log("Распаковано файлов: %d" % count)
        else:
            folder = local_source_dir()
            if folder is None:
                raise InstallError(
                    "Не найден архив лаунчера. Укажите ссылку для скачивания "
                    "или положите payload.zip рядом с установщиком.")
            count = _copy_sources(folder, stage)
            if log:
                log("Скопировано файлов: %d" % count)
    if not (stage / "main.py").is_file():
        raise InstallError("В архиве нет main.py — это не сборка лаунчера.")
    return stage


def _write_launcher(install_dir: Path, python: str) -> None:
    app_exe = install_dir / APP_EXE_NAME
    if python:
        pythonw = Path(python).with_name("pythonw.exe")
        runner = pythonw if pythonw.is_file() else Path(python)
        (install_dir / "python_path.txt").write_text(python, "utf-8")
        command = "\"%s\" main.py" % runner
    else:
        command = ""
    if app_exe.is_file():
        command = "\"%s\"" % app_exe
    content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "cd /d \"%%~dp0\"\r\n"
        "start \"\" %s\r\n" % command
    )
    (install_dir / "launcher.cmd").write_text(content, "utf-8")
    uninstall = install_dir / "uninstall.cmd"
    uninstall.write_text(
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "echo Удаляются ярлыки MC Launcher…\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \""
        "$n='%s'; "
        "@([Environment]::GetFolderPath('Desktop'),"
        "[Environment]::GetFolderPath('Programs')) | ForEach-Object { "
        "$p=Join-Path $_ ($n + '.lnk'); if (Test-Path $p) "
        "{ Remove-Item $p -Force } }\"\r\n"
        "echo Папка лаунчера: %%~dp0\r\n"
        "echo Удалите её вручную, чтобы освободить место.\r\n"
        "pause\r\n" % APP_NAME.replace("'", "''"), "utf-8")


def perform_install(install_dir: Path, source: str = "bundled",
                    url: str = "", make_shortcuts: bool = False,
                    desktop: bool = True, start_menu: bool = True,
                    launch: bool = False, python_override: str = "",
                    progress=None, log=None,
                    payload: Path | None = None) -> dict:
    install_dir = Path(install_dir).expanduser()
    release = read_release()
    temp_root = Path(tempfile.mkdtemp(prefix="mc-installer-"))
    try:
        stage = _prepare_payload(source, url, release, temp_root, log,
                                 progress, payload=payload)
        python = ""
        if (stage / APP_EXE_NAME).is_file():
            # Самостоятельный MC Launcher.exe не требует установленного
            # Python; путь к нему ищем только для запасного запуска.
            python = find_python(install_dir, python_override)
            if log:
                log("Лаунчер: %s" % APP_EXE_NAME)
        else:
            python = find_python(install_dir, python_override)
            if not python:
                python = install_python(install_dir, release, log=log,
                                        progress=progress)
            if log:
                log("Python: %s" % python)
        install_dir.mkdir(parents=True, exist_ok=True)
        # config.json и папка launcher принадлежат пользователю — сохраняем.
        for item in stage.iterdir():
            if item.name == "config.json":
                continue
            dest = install_dir / item.name
            try:
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dest)
            except PermissionError as exc:
                raise InstallError(
                    "Файл %s занят. Закройте MC Launcher и повторите "
                    "установку." % item.name) from exc
        _write_launcher(install_dir, python)
        if make_shortcuts:
            create_shortcuts(install_dir, python, desktop, start_menu, log=log)
        if launch:
            app_exe = install_dir / APP_EXE_NAME
            if app_exe.is_file():
                subprocess.Popen([str(app_exe)], cwd=str(install_dir),
                                 close_fds=True)
            else:
                pythonw = Path(python).with_name("pythonw.exe")
                runner = str(pythonw if pythonw.is_file() else Path(python))
                subprocess.Popen([runner, "main.py"], cwd=str(install_dir),
                                 close_fds=True)
            if log:
                log("Лаунчер запущен.")
        if log:
            log("Готово: %s" % install_dir)
        return {"install_dir": str(install_dir), "python": python,
                "payload": source}
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


# ----------------------------------------------------------------------- CLI --
def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Установщик MC Launcher")
    parser.add_argument("--silent", action="store_true",
                        help="без интерфейса, сразу установить")
    parser.add_argument("--dir", default=str(default_dir()),
                        help="папка установки")
    parser.add_argument("--url", default=release_url(),
                        help="ссылка на ZIP с лаунчером")
    parser.add_argument("--payload", default="",
                        help="локальный ZIP или папка с исходниками")
    parser.add_argument("--python", default="", help="путь к python.exe")
    parser.add_argument("--no-shortcuts", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    return parser.parse_args()


def run_silent(args: argparse.Namespace) -> int:
    source = "download" if args.url else "bundled"
    payload = Path(args.payload) if args.payload else None
    try:
        perform_install(
            Path(args.dir), source=source, url=args.url,
            make_shortcuts=not args.no_shortcuts,
            launch=not args.no_launch, python_override=args.python,
            progress=None, log=lambda line: print(line), payload=payload)
        return 0
    except InstallError as exc:
        print("ОШИБКА: %s" % exc)
        return 1


# ----------------------------------------------------------------------- GUI --
BG = "#14101f"
CARD = "#1d1730"
SOFT = "#2a2142"
FG = "#f2edff"
MUTED = "#a99cc4"
ACCENT = "#8b5cf6"
BORDER = "#352a52"


def run_gui(args: argparse.Namespace) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("Установка %s" % APP_NAME)
    root.configure(bg=BG)
    root.geometry("720x620")
    root.minsize(680, 580)
    icon = BASE_DIR / "icon.ico"
    if icon.is_file():
        try:
            root.iconbitmap(default=str(icon))
        except tk.TclError:
            pass
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BG, foreground=FG, font=("Segoe UI", 10))
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("TEntry", fieldbackground=CARD, foreground=FG,
                    insertcolor=FG, bordercolor=BORDER, lightcolor=CARD,
                    darkcolor=CARD, padding=7)
    style.configure("TButton", background=SOFT, foreground=FG,
                    bordercolor=BORDER, padding=(16, 8))
    style.map("TButton", background=[("active", "#3a2d5c")])
    style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                    bordercolor=ACCENT)
    style.map("Accent.TButton", background=[("active", "#7c4ce0")])
    style.configure("TCheckbutton", background=BG, foreground=FG)
    style.map("TCheckbutton", background=[("active", BG)])
    style.configure("TRadiobutton", background=BG, foreground=FG)
    style.map("TRadiobutton", background=[("active", BG)])
    style.configure("Horizontal.TProgressbar", background=ACCENT,
                    troughcolor=CARD, bordercolor=CARD, lightcolor=ACCENT,
                    darkcolor=ACCENT)

    box = tk.Frame(root, bg=BG, padx=30, pady=24)
    box.pack(fill="both", expand=True)
    box.columnconfigure(0, weight=1)

    title = tk.Frame(box, bg=BG)
    title.grid(row=0, column=0, sticky="ew")
    title.columnconfigure(0, weight=1)
    tk.Label(title, text="MC Launcher", bg=BG, fg=ACCENT,
             font=("Segoe UI", 24, "bold")).grid(row=0, column=0, sticky="w")
    tk.Label(title, text="Установка лаунчера • версия %s" % APP_VERSION,
             bg=BG, fg=MUTED, font=("Segoe UI", 9)).grid(
        row=0, column=1, sticky="e")

    tk.Label(box, text="Папка установки", bg=BG, fg=MUTED,
             font=("Segoe UI", 9)).grid(row=1, column=0, sticky="w",
                                        pady=(22, 4))
    path_row = tk.Frame(box, bg=BG)
    path_row.grid(row=2, column=0, sticky="ew")
    path_row.columnconfigure(0, weight=1)
    path_var = tk.StringVar(value=args.dir)
    ttk.Entry(path_row, textvariable=path_var).grid(row=0, column=0,
                                                    sticky="ew", ipady=2)

    def browse() -> None:
        chosen = filedialog.askdirectory(title="Куда установить лаунчер",
                                         initialdir=path_var.get() or ".")
        if chosen:
            path_var.set(chosen)

    ttk.Button(path_row, text="Обзор…", command=browse).grid(
        row=0, column=1, padx=(8, 0))

    source_var = tk.StringVar(
        value="download" if args.url else "bundled")
    source_box = tk.Frame(box, bg=BG)
    source_box.grid(row=3, column=0, sticky="ew", pady=(16, 0))
    source_box.columnconfigure(1, weight=1)
    ttk.Radiobutton(source_box, text="Использовать встроенный архив",
                    variable=source_var, value="bundled").grid(
        row=0, column=0, columnspan=2, sticky="w")
    ttk.Radiobutton(source_box, text="Скачать архив по ссылке",
                    variable=source_var, value="download").grid(
        row=1, column=0, sticky="w", pady=(4, 0))
    url_var = tk.StringVar(value=args.url)
    url_entry = ttk.Entry(source_box, textvariable=url_var)
    url_entry.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(4, 0))

    def sync_source() -> None:
        state = "normal" if source_var.get() == "download" else "disabled"
        url_entry.configure(state=state)

    source_var.trace_add("write", lambda *_: sync_source())
    sync_source()

    options = tk.Frame(box, bg=BG)
    options.grid(row=4, column=0, sticky="w", pady=(16, 0))
    desktop_var = tk.BooleanVar(value=True)
    menu_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(options, text="Ярлык на рабочем столе",
                    variable=desktop_var).grid(row=0, column=0, sticky="w")
    ttk.Checkbutton(options, text="Ярлык в меню «Пуск»",
                    variable=menu_var).grid(row=0, column=1, sticky="w",
                                            padx=(20, 0))
    ttk.Checkbutton(options, text="Запустить после установки",
                    variable=launch_var).grid(row=0, column=2, sticky="w",
                                              padx=(20, 0))

    progress = ttk.Progressbar(box, mode="determinate", maximum=100)
    progress.grid(row=5, column=0, sticky="ew", pady=(18, 6))
    status_var = tk.StringVar(value="Готов к установке")
    tk.Label(box, textvariable=status_var, bg=BG, fg=MUTED,
             font=("Segoe UI", 9), anchor="w").grid(row=6, column=0,
                                                    sticky="ew")
    log_text = tk.Text(box, height=9, bg=CARD, fg="#d8cff0", relief="flat",
                       bd=0, highlightthickness=1, highlightbackground=BORDER,
                       insertbackground=FG, font=("Consolas", 9), padx=8,
                       pady=6, state="disabled")
    log_text.grid(row=7, column=0, sticky="nsew", pady=(10, 0))
    box.rowconfigure(7, weight=1)

    buttons = tk.Frame(box, bg=BG)
    buttons.grid(row=8, column=0, sticky="e", pady=(16, 0))
    install_btn = ttk.Button(buttons, text="Установить",
                             style="Accent.TButton")
    install_btn.pack(side="right")
    close_btn = ttk.Button(buttons, text="Закрыть", command=root.destroy)
    close_btn.pack(side="right", padx=(0, 8))

    events = queue.Queue()

    def log(line: str) -> None:
        events.put(("log", line))

    def set_progress(value: float) -> None:
        events.put(("progress", value))

    def do_install() -> None:
        destination = path_var.get().strip()
        if not destination:
            messagebox.showwarning("Установка", "Укажите папку установки.")
            return
        source = source_var.get()
        url = url_var.get().strip()
        if source == "download" and not url:
            messagebox.showwarning("Установка",
                                   "Укажите ссылку на ZIP с лаунчером.")
            return
        install_btn.configure(state="disabled")
        close_btn.configure(state="disabled")
        status_var.set("Устанавливаю…")

        def worker() -> None:
            try:
                result = perform_install(
                    Path(destination), source=source, url=url,
                    make_shortcuts=desktop_var.get() or menu_var.get(),
                    desktop=desktop_var.get(), start_menu=menu_var.get(),
                    launch=launch_var.get(), python_override=args.python,
                    progress=lambda done, total: events.put(
                        ("progress", (done, total))),
                    log=log)
                events.put(("done", result))
            except Exception as exc:  # noqa: BLE001
                events.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    install_btn.configure(command=do_install)

    def pump() -> None:
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "log":
                    log_text.configure(state="normal")
                    log_text.insert("end", str(value) + "\n")
                    log_text.see("end")
                    log_text.configure(state="disabled")
                elif kind == "progress":
                    if isinstance(value, tuple):
                        done, total = value
                        if total:
                            progress["value"] = min(100.0, done * 100.0 / total)
                            status_var.set("Скачано %.1f / %.1f МБ"
                                           % (done / 1048576.0,
                                              total / 1048576.0))
                    else:
                        progress["value"] = value
                elif kind == "done":
                    progress["value"] = 100
                    status_var.set("Установка завершена")
                    install_btn.configure(state="normal", text="Готово")
                    close_btn.configure(state="normal")
                    messagebox.showinfo(
                        "Установка завершена",
                        "MC Launcher установлен в:\n%s" %
                        value.get("install_dir"))
                elif kind == "error":
                    status_var.set("Ошибка установки")
                    install_btn.configure(state="normal")
                    close_btn.configure(state="normal")
                    messagebox.showerror("Ошибка установки", str(value))
                    log(value)
        except queue.Empty:
            pass
        root.after(120, pump)

    pump()
    root.mainloop()
    return 0


def main() -> int:
    args = _parse_args()
    if args.silent:
        return run_silent(args)
    try:
        return run_gui(args)
    except Exception as exc:  # noqa: BLE001 - например, нет дисплея
        print("Не удалось открыть окно установщика: %s" % exc)
        return run_silent(args)


if __name__ == "__main__":
    sys.exit(main())
