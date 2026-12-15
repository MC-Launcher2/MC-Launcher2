# -*- coding: utf-8 -*-
"""Резервные копии миров активной сборки."""
from __future__ import annotations

import os
import re
import shutil
import time
import zipfile
from pathlib import Path


class BackupError(Exception):
    pass


def folder(instance_dir) -> Path:
    return Path(instance_dir) / "backups"


def saves_dir(instance_dir) -> Path:
    return Path(instance_dir) / "saves"


def _safe_note(note: str) -> str:
    note = re.sub(r"[^A-Za-z0-9._-]+", "-", note or "").strip("-._")
    return note[:32]


def _world_files(instance_dir) -> list:
    saves = saves_dir(instance_dir)
    if not saves.is_dir():
        return []
    return [path for path in saves.rglob("*") if path.is_file()]


def create(instance_dir, note: str = "", progress=None,
           log=None) -> Path:
    files = _world_files(instance_dir)
    if not files:
        raise BackupError("В папке saves пока нет миров")
    root = folder(instance_dir)
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = ("-" + _safe_note(note)) if _safe_note(note) else ""
    target = root / ("worlds-%s%s.zip" % (stamp, suffix))
    counter = 2
    while target.exists():
        target = root / ("worlds-%s%s-%d.zip" % (stamp, suffix, counter))
        counter += 1
    temporary = target.with_name(target.name + ".part")
    saves = saves_dir(instance_dir)
    total = len(files)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=6) as archive:
            for index, path in enumerate(files, 1):
                relative = path.relative_to(saves).as_posix()
                archive.write(path, "saves/" + relative)
                if progress:
                    progress(index, total, relative)
        os.replace(str(temporary), str(target))
    except (OSError, zipfile.BadZipFile) as exc:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise BackupError("Не удалось создать бэкап: %s" % exc) from exc
    if log:
        log("Создан бэкап миров: %s (%.1f МБ)"
            % (target.name, target.stat().st_size / 1048576.0))
    return target


def entries(instance_dir) -> list:
    root = folder(instance_dir)
    result = []
    if not root.is_dir():
        return result
    for path in root.glob("worlds-*.zip"):
        if not path.is_file():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        result.append({
            "path": path,
            "name": path.name,
            "size": stat.st_size,
            "mtime": stat.st_mtime,
        })
    result.sort(key=lambda item: item["mtime"], reverse=True)
    return result


def _checked_archive(instance_dir, archive) -> Path:
    root = folder(instance_dir).resolve()
    archive = Path(archive)
    try:
        resolved = archive.resolve()
    except OSError:
        resolved = archive
    if resolved.parent != root:
        raise BackupError("Архив находится вне папки бэкапов")
    return archive


def _safe_member(name: str) -> str:
    name = name.replace("\\", "/")
    if name.startswith("/") or ".." in name.split("/"):
        raise BackupError("Недопустимый путь в архиве: %s" % name)
    return name


def restore(instance_dir, archive, make_backup: bool = True,
            progress=None, log=None) -> Path:
    """Восстанавливает saves из архива. Текущие миры сохраняются отдельно."""
    archive = _checked_archive(instance_dir, archive)
    if not archive.is_file():
        raise BackupError("Архив бэкапа не найден")
    if not zipfile.is_zipfile(archive):
        raise BackupError("Файл бэкапа повреждён")
    backup = None
    if make_backup and _world_files(instance_dir):
        backup = create(instance_dir, note="before-restore", log=log)
    instance_dir = Path(instance_dir)
    saves = saves_dir(instance_dir)
    temporary = instance_dir / (".saves-restore-%d" % int(time.time()))
    try:
        with zipfile.ZipFile(archive) as source:
            members = []
            for name in source.namelist():
                if not name.startswith("saves/") or name.endswith("/"):
                    continue
                relative = _safe_member(name[len("saves/"):])
                members.append((name, relative))
            total = len(members)
            if not members:
                raise BackupError("В архиве нет папки saves")
            for index, (name, relative) in enumerate(members, 1):
                target = (temporary / relative).resolve()
                if temporary.resolve() not in target.parents:
                    raise BackupError("Недопустимый путь в архиве")
                target.parent.mkdir(parents=True, exist_ok=True)
                with source.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 18)
                if progress:
                    progress(index, total, relative)
        if saves.exists():
            shutil.rmtree(saves)
        temporary.replace(saves)
    except (OSError, zipfile.BadZipFile) as exc:
        shutil.rmtree(temporary, ignore_errors=True)
        raise BackupError("Не удалось восстановить бэкап: %s" % exc) from exc
    except BackupError:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    if log:
        log("Миры восстановлены из %s" % archive.name)
    return backup or archive


def remove(instance_dir, archive) -> None:
    archive = _checked_archive(instance_dir, archive)
    try:
        archive.unlink()
    except OSError as exc:
        raise BackupError("Не удалось удалить бэкап: %s" % exc) from exc
