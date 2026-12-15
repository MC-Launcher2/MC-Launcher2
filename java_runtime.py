# -*- coding: utf-8 -*-
"""Автоматическая загрузка Java (Eclipse Temurin) с Adoptium.

Без сторонних зависимостей: только стандартная библиотека Python.
Скачанный JDK распаковывается в <game_dir>/launcher/java/temurin-<major>.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional, Tuple

API = "https://api.adoptium.net/v3/assets/latest/%d/hotspot"
USER_AGENT = "MC-Launcher/1.0 (local Minecraft launcher)"
TIMEOUT = 60

# LTS-версии, на которые можно откатиться, если точной сборки нет.
LTS = (8, 11, 17, 21, 25)

ProgressCb = Callable[[int, int], None]


class JavaRuntimeError(Exception):
    """Понятная пользователю ошибка загрузки Java."""


def _arch() -> str:
    return "x86" if sys.maxsize <= 2 ** 32 else "x64"


def _get_json(url: str):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise JavaRuntimeError("Adoptium ответил HTTP %s" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise JavaRuntimeError("Нет связи с Adoptium: %s" % exc)


def _pick_package(items: list) -> Optional[dict]:
    """Выбирает zip с JDK для Windows и текущей разрядности."""
    arch = _arch()
    for item in items or []:
        binary = item.get("binary") or {}
        package = binary.get("package") or {}
        if binary.get("os") != "windows":
            continue
        if binary.get("image_type") != "jdk":
            continue
        if binary.get("architecture") != arch:
            continue
        if package.get("link") and package.get("name"):
            return package
    return None


def fetch_package(major: int) -> Tuple[dict, int]:
    """Возвращает (данные файла, фактическая major-версия).

    Для снятых с поддержки версий (например, Java 16) берём ближайшую LTS.
    """
    tried = []
    candidates = [int(major)]
    candidates += [value for value in LTS if value > int(major)]
    last_error = ""
    for version in candidates:
        if version in tried:
            continue
        tried.append(version)
        url = API % version + "?architecture=%s&image_type=jdk&os=windows" \
                             "&vendor=eclipse" % _arch()
        try:
            items = _get_json(url)
        except JavaRuntimeError as exc:
            last_error = str(exc)
            continue
        package = _pick_package(items)
        if package:
            return package, version
        last_error = "Adoptium не предложил сборку Java %d" % version
    raise JavaRuntimeError(last_error or "Не удалось найти сборку Java")


def find_java(root: Path) -> Optional[str]:
    """Ищет bin/java.exe внутри папки (на любой глубине)."""
    root = Path(root)
    if not root.is_dir():
        return None
    try:
        found = sorted(root.rglob("bin/java.exe"))
    except OSError:
        return None
    return str(found[0]) if found else None


def find_runtimes(root: Path) -> list:
    """Все скачанные лаунчером Java: [(путь, major)]."""
    root = Path(root)
    if not root.is_dir():
        return []
    result = []
    for path in sorted(root.rglob("bin/java.exe")):
        result.append(str(path))
    return result


def runtime_dir(root: Path, major: int) -> Path:
    return Path(root) / ("temurin-%d" % int(major))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, dest: Path, size: int,
              progress: Optional[ProgressCb]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=180) as response, \
                open(part, "wb") as handle:
            total = int(size or response.headers.get("Content-Length") or 0)
            while True:
                chunk = response.read(262144)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total or done)
        os.replace(str(part), str(dest))
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


def _extract(archive: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    base = target.resolve()
    with zipfile.ZipFile(str(archive)) as zf:
        for info in zf.infolist():
            name = info.filename
            if not name or name.endswith("/"):
                continue
            destination = (target / name).resolve()
            try:
                destination.relative_to(base)
            except ValueError:
                continue  # защита от zip-slip
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as source, open(destination, "wb") as out:
                shutil.copyfileobj(source, out, 1 << 20)


def install(major: int, root: Path,
            progress: Optional[ProgressCb] = None,
            log=None) -> Tuple[str, int]:
    """Скачивает и распаковывает JDK. Возвращает (java.exe, major)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    existing = find_java(runtime_dir(root, major))
    if existing:
        if log:
            log("Java %d уже установлена: %s" % (major, existing))
        return existing, int(major)

    if log:
        log("Запрашиваю Java %d у Adoptium…" % major)
    package, actual = fetch_package(major)
    target = runtime_dir(root, actual)
    existing = find_java(target)
    if existing:
        return existing, actual

    name = package.get("name") or ("temurin-%d.zip" % actual)
    link = package.get("link") or ""
    if not link:
        raise JavaRuntimeError("Adoptium не дал ссылку на скачивание")
    checksum = (package.get("checksum") or "").lower()
    size = int(package.get("size") or 0)

    if log:
        log("Скачиваю %s (%.0f МБ)…" % (name, size / 1048576.0))
    archive = root / name
    _download(link, archive, size, progress)
    try:
        if checksum and _sha256(archive) != checksum:
            raise JavaRuntimeError("Файл Java повреждён (sha256 не совпал)")
        if log:
            log("Распаковываю Java %d…" % actual)
        temp = target.with_name(target.name + ".tmp")
        if temp.exists():
            import shutil
            shutil.rmtree(temp, ignore_errors=True)
        _extract(archive, temp)
        java = find_java(temp)
        if not java:
            raise JavaRuntimeError("В архиве Java не найден bin/java.exe")
        if target.exists():
            import shutil
            shutil.rmtree(target, ignore_errors=True)
        os.replace(str(temp), str(target))
        java = find_java(target)
        if not java:
            raise JavaRuntimeError("Не удалось подготовить Java")
        if log:
            log("Java %d установлена: %s" % (actual, java))
        return java, actual
    finally:
        try:
            if archive.exists():
                archive.unlink()
        except OSError:
            pass
