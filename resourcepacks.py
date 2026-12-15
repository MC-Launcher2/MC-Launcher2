# -*- coding: utf-8 -*-
"""Ресурспаки: установка с Modrinth, папка resourcepacks и options.txt."""
from __future__ import annotations

import json
import re
from pathlib import Path

import modrinth

OPTIONS_LINE = "resourcePacks:"


def folder(instance_dir) -> Path:
    return Path(instance_dir) / "resourcepacks"


def options_path(instance_dir) -> Path:
    return Path(instance_dir) / "options.txt"


def _read_lines(path: Path) -> list:
    try:
        return path.read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _parse_packs(lines: list) -> list:
    for line in lines:
        if line.startswith(OPTIONS_LINE):
            raw = line[len(OPTIONS_LINE):].strip()
            try:
                value = json.loads(raw)
            except ValueError:
                return []
            if isinstance(value, list):
                return [str(item) for item in value]
            return []
    return []


def enabled_entries(instance_dir) -> set:
    values = _parse_packs(_read_lines(options_path(instance_dir)))
    return {value.casefold() for value in values}


def _packs_line(values: list) -> str:
    return OPTIONS_LINE + json.dumps(values, ensure_ascii=False,
                                     separators=(",", ":"))


def _write_packs(instance_dir, values: list) -> None:
    path = options_path(instance_dir)
    lines = _read_lines(path)
    line = _packs_line(values)
    for index, old in enumerate(lines):
        if old.startswith(OPTIONS_LINE):
            lines[index] = line
            break
    else:
        lines.append(line)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", "utf-8")
    except OSError as exc:
        raise OSError("Не удалось обновить options.txt: %s" % exc) from exc


def _entry_names(path: Path) -> list:
    name = path.name
    return ["file/" + name, name]


def _bare(value: str) -> str:
    value = value.replace("\\", "/").casefold()
    return value[5:] if value.startswith("file/") else value


def _same_entry(left: str, right: str) -> bool:
    return _bare(left) == _bare(right)


def _unique_name(values: list, item: str) -> None:
    if not any(_same_entry(value, item) for value in values):
        values.append(item)


def set_enabled(instance_dir, path, enabled: bool) -> None:
    path = Path(path)
    values = _parse_packs(_read_lines(options_path(instance_dir)))
    entries = _entry_names(path)
    if enabled:
        if not values:
            values = ["vanilla"]
        _unique_name(values, entries[0])
    else:
        values = [value for value in values
                  if not any(_same_entry(value, entry) for entry in entries)]
        if not values:
            values = ["vanilla"]
    _write_packs(instance_dir, values)


def installed(instance_dir) -> list:
    """Установленные ресурспаки с признаком включения из options.txt."""
    root = folder(instance_dir)
    result = []
    if not root.is_dir():
        return result
    enabled = enabled_entries(instance_dir)
    for path in sorted(root.iterdir()):
        if not path.is_file() or not path.name.lower().endswith(".zip"):
            continue
        entries = {entry.casefold() for entry in _entry_names(path)}
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        result.append({
            "path": path,
            "filename": path.name,
            "name": path.name[:-4] if path.name.lower().endswith(".zip")
                    else path.name,
            "enabled": bool(entries & enabled),
            "size": size,
        })
    result.sort(key=lambda item: (not item["enabled"],
                                  item["name"].lower()))
    return result


def plan(project_id: str, game_version: str, root: dict | None = None) -> list:
    entries = modrinth.resolve(project_id, game_version, "", root=root,
                               prefer_stable=True)
    return entries[:1]


def install(project_id: str, game_version: str, instance_dir,
            root: dict | None = None, log=None) -> Path:
    entries = plan(project_id, game_version, root)
    if not entries:
        raise modrinth.ModrinthError(
            "У ресурспака нет файла для скачивания")
    entry = entries[0]
    target_dir = folder(instance_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / entry["filename"]
    modrinth.download(entry["url"], target, entry.get("sha512") or "",
                      log=log)
    try:
        set_enabled(instance_dir, target, True)
    except OSError:
        pass
    return target


def remove(instance_dir, path) -> None:
    root = folder(instance_dir).resolve()
    path = Path(path)
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    if resolved != root and root not in resolved.parents:
        raise ValueError("Файл вне папки ресурспаков")
    try:
        set_enabled(instance_dir, path, False)
    except OSError:
        pass
    path.unlink()


def safe_note(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text or "").strip("-._")
    return text[:40]
