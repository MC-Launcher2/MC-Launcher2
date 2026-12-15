# -*- coding: utf-8 -*-
"""Шейдерпаки: установка с Modrinth и управление папкой shaderpacks."""
from __future__ import annotations

from pathlib import Path

import modrinth


def folder(instance_dir) -> Path:
    return Path(instance_dir) / "shaderpacks"


def plan(project_id: str, game_version: str, root: dict | None = None) -> list:
    """Файл шейдерпака; зависимости самого пака не устанавливаем."""
    entries = modrinth.resolve(project_id, game_version, "", root=root,
                               prefer_stable=True)
    return entries[:1]


def install(project_id: str, game_version: str, shader_dir: Path,
            root: dict | None = None, log=None) -> Path:
    entries = plan(project_id, game_version, root)
    if not entries:
        raise modrinth.ModrinthError("У шейдерпака нет файла для скачивания")
    entry = entries[0]
    shader_dir = Path(shader_dir)
    shader_dir.mkdir(parents=True, exist_ok=True)
    target = shader_dir / entry["filename"]
    modrinth.download(entry["url"], target, entry.get("sha512") or "",
                      log=log)
    return target


def installed(shader_dir: Path) -> list:
    """Установленные .zip и .zip.disabled в папке shaderpacks."""
    shader_dir = Path(shader_dir)
    result = []
    if not shader_dir.is_dir():
        return result
    for path in sorted(shader_dir.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        if name.endswith(".zip"):
            enabled = True
        elif name.endswith(".zip.disabled"):
            enabled = False
        else:
            continue
        shown = name
        for suffix in (".zip.disabled", ".zip"):
            if shown.endswith(suffix):
                shown = shown[:-len(suffix)]
                break
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        result.append({
            "path": path,
            "filename": name,
            "name": shown,
            "enabled": enabled,
            "size": size,
        })
    result.sort(key=lambda item: item["name"].lower())
    return result


def set_enabled(path: Path, enabled: bool) -> Path:
    path = Path(path)
    name = path.name
    if enabled and name.endswith(".zip.disabled"):
        target = path.with_name(name[:-len(".disabled")])
        path.rename(target)
        return target
    if not enabled and name.endswith(".zip"):
        target = path.with_name(name + ".disabled")
        path.rename(target)
        return target
    return path


def remove(path: Path) -> None:
    Path(path).unlink()


def loader_targets(loader: str) -> list:
    """Проекты Modrinth, которые включают шейдеры для этого загрузчика."""
    if loader == "fabric":
        return [("iris", "fabric")]
    if loader == "quilt":
        return [("iris", "quilt"), ("iris", "fabric")]
    if loader == "neoforge":
        return [("iris", "neoforge"), ("oculus", "neoforge")]
    if loader == "forge":
        return [("oculus", "forge"), ("oculus", "neoforge")]
    return []


def install_loader(loader: str, game_version: str, mods_dir: Path,
                   log=None) -> list:
    """Ставит Iris (или Oculus для Forge) и его обязательные зависимости."""
    targets = loader_targets(loader)
    if not targets:
        raise modrinth.ModrinthError(
            "Сначала выберите Fabric, Quilt, Forge или NeoForge")
    last_error = None
    for project_id, loader_key in targets:
        try:
            entries = modrinth.resolve(project_id, game_version, loader_key,
                                       prefer_stable=True)
        except modrinth.ModrinthError as exc:
            last_error = exc
            continue
        if not entries:
            continue
        modrinth.install_plan(entries, mods_dir, log=log)
        return entries
    raise modrinth.ModrinthError(
        "Нет версии Iris/Oculus для Minecraft %s (%s).\n%s"
        % (game_version, loader,
           str(last_error) if last_error else "проверьте загрузчик"))
