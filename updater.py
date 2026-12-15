# -*- coding: utf-8 -*-
"""Проверка и установка обновлений MC Launcher.

Манифест — JSON вида release.json: {"version", "url", "sha256"}. Источником
может быть HTTPS-ссылка (config.json → ``update_url``) или локальный файл
release.json рядом с EXE / в папке dist.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

USER_AGENT = "MC-Launcher-Updater/1.0"


class UpdateError(Exception):
    pass


def parse_version(value) -> tuple:
    parts = []
    for chunk in re.findall(r"\d+", str(value or "")):
        parts.append(int(chunk))
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def is_newer(remote: str, current: str) -> bool:
    return parse_version(remote) > parse_version(current)


def find_manifest(cfg: dict, app_dir: Path) -> str:
    """Откуда брать release.json: настройка update_url или файл рядом."""
    configured = str((cfg or {}).get("update_url") or "").strip()
    if configured:
        return configured
    app_dir = Path(app_dir)
    for candidate in (app_dir / "release.json",
                      app_dir / "dist" / "release.json"):
        if candidate.is_file():
            return str(candidate)
    return ""


def _is_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def _read_bytes(source: str, timeout: int = 15) -> bytes:
    if _is_url(source):
        request = urllib.request.Request(
            source, headers={"User-Agent": USER_AGENT,
                             "Cache-Control": "no-cache"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise UpdateError("Не удалось получить список обновлений: %s"
                              % exc) from exc
    path = Path(source)
    try:
        return path.read_bytes()
    except OSError as exc:
        raise UpdateError("Не удалось прочитать %s: %s" % (path, exc)) from exc


def load_manifest(source: str) -> dict:
    source = str(source or "").strip()
    if not source:
        raise UpdateError("Адрес обновлений не настроен: укажите update_url "
                          "в config.json или положите release.json рядом "
                          "с лаунчером.")
    try:
        data = json.loads(_read_bytes(source).decode("utf-8-sig"))
    except UpdateError:
        raise
    except (ValueError, UnicodeError) as exc:
        raise UpdateError("Некорректный release.json: %s" % exc) from exc
    if not isinstance(data, dict) or not data.get("version"):
        raise UpdateError("В release.json нет поля version")
    url = str(data.get("url") or "").strip()
    if url and not _is_url(url):
        # Относительная ссылка рядом с локальным манифестом.
        if not Path(url).is_absolute():
            url = str((Path(source).parent / url).resolve()) \
                if not _is_url(source) else \
                urllib.parse.urljoin(source, url)
    data["url"] = url
    data["sha256"] = str(data.get("sha256") or "").strip().lower()
    return data


def check(source: str, current_version: str) -> dict:
    manifest = load_manifest(source)
    remote = str(manifest.get("version") or "")
    available = is_newer(remote, current_version)
    if available and (not manifest.get("url") or not manifest.get("sha256")):
        raise UpdateError("В release.json нет ссылки на архив или sha256")
    return {
        "version": remote,
        "current": current_version,
        "available": available,
        "url": manifest.get("url") or "",
        "sha256": manifest.get("sha256") or "",
        "notes": manifest.get("notes") or "",
    }


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, dest, expected_sha256: str = "", progress=None,
             timeout: int = 120) -> Path:
    """Скачивает архив обновления (или берёт локальный) и сверяет sha256."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".part")
    expected = str(expected_sha256 or "").strip().lower()
    try:
        if _is_url(url):
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT})
            try:
                response = urllib.request.urlopen(request, timeout=timeout)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise UpdateError("Не удалось скачать обновление: %s"
                                  % exc) from exc
            with response, open(temporary, "wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = response.read(1 << 16)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
        elif Path(url).is_file():
            temporary.write_bytes(Path(url).read_bytes())
        else:
            raise UpdateError("Архив обновления не найден: %s" % url)
        actual = sha256_file(temporary)
        if expected and actual != expected:
            raise UpdateError("sha256 архива не совпал — обновление "
                              "отменено.")
        os.replace(str(temporary), str(dest))
        return dest
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


def safe_extract(archive_path, target_dir) -> Path:
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    root = target_dir.resolve()
    try:
        archive = zipfile.ZipFile(archive_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise UpdateError("Повреждён архив обновления: %s" % exc) from exc
    with archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.endswith("/"):
                continue
            target = (root / name).resolve()
            if target != root and root not in target.parents:
                raise UpdateError("Недопустимый путь в архиве: %s" % name)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(target, "wb") as out:
                while True:
                    chunk = source.read(1 << 18)
                    if not chunk:
                        break
                    out.write(chunk)
    return target_dir


def _ps_quote(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def apply_update(staging_dir, install_dir, pid: int,
                 exe_name: str = "MC Launcher.exe") -> Path:
    """Запускает фоновый скрипт: ждёт выхода лаунчера, копирует файлы,
    перезапускает EXE. Возвращает путь к скрипту."""
    staging_dir = Path(staging_dir)
    install_dir = Path(install_dir)
    script_dir = Path(tempfile.mkdtemp(prefix="mc-update-"))
    script = script_dir / "apply_update.ps1"
    exe = install_dir / exe_name
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "try { Wait-Process -Id %d -Timeout 60 -ErrorAction SilentlyContinue } "
        "catch {}" % int(pid),
        "Start-Sleep -Milliseconds 700",
        "Copy-Item -Path %s -Destination %s -Recurse -Force"
        % (_ps_quote(str(staging_dir) + "\\*"), _ps_quote(str(install_dir))),
        "Remove-Item -LiteralPath %s -Recurse -Force "
        "-ErrorAction SilentlyContinue" % _ps_quote(str(staging_dir)),
        "if (Test-Path -LiteralPath %s) { Start-Process -FilePath %s "
        "-WorkingDirectory %s }" % (_ps_quote(str(exe)), _ps_quote(str(exe)),
                                    _ps_quote(str(install_dir))),
    ]
    script.write_text("\n".join(lines) + "\n", "utf-8-sig")
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                 | getattr(subprocess, "DETACHED_PROCESS", 0))
    subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-WindowStyle", "Hidden", "-File", str(script)],
        creationflags=flags, close_fds=True)
    return script
