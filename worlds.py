# -*- coding: utf-8 -*-
"""Миры Minecraft (папка saves сборки): список сохранений и чтение level.dat."""
from __future__ import annotations

import gzip
import struct
from pathlib import Path

GAME_MODES = {0: "Выживание", 1: "Творчество", 2: "Приключение",
              3: "Наблюдатель"}


class NBTError(Exception):
    pass


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > len(self.data):
            raise NBTError("файл NBT обрезан")
        chunk = self.data[self.pos:self.pos + count]
        self.pos += count
        return chunk

    def unpack(self, fmt: str):
        size = struct.calcsize(fmt)
        values = struct.unpack(fmt, self.take(size))
        return values[0] if len(values) == 1 else values

    def string(self) -> str:
        length = self.unpack(">H")
        return self.take(length).decode("utf-8", "replace")

    def payload(self, tag_type: int, depth: int = 0):
        if depth > 64:
            raise NBTError("слишком глубокая вложенность NBT")
        if tag_type == 0:
            return None
        if tag_type == 1:
            return self.unpack(">b")
        if tag_type == 2:
            return self.unpack(">h")
        if tag_type == 3:
            return self.unpack(">i")
        if tag_type == 4:
            return self.unpack(">q")
        if tag_type == 5:
            return self.unpack(">f")
        if tag_type == 6:
            return self.unpack(">d")
        if tag_type == 7:
            length = self.unpack(">i")
            return self.take(max(0, length))
        if tag_type == 8:
            return self.string()
        if tag_type == 9:
            element = self.unpack(">b")
            length = self.unpack(">i")
            if element == 0 or length <= 0:
                return []
            return [self.payload(element, depth + 1)
                    for _ in range(min(length, 1 << 20))]
        if tag_type == 10:
            result = {}
            while True:
                kind = self.unpack(">b")
                if kind == 0:
                    return result
                name = self.string()
                result[name] = self.payload(kind, depth + 1)
        if tag_type == 11:
            length = self.unpack(">i")
            if length <= 0:
                return []
            return list(struct.unpack(">%di" % length,
                                      self.take(4 * length)))
        if tag_type == 12:
            length = self.unpack(">i")
            if length <= 0:
                return []
            return list(struct.unpack(">%dq" % length,
                                      self.take(8 * length)))
        raise NBTError("неизвестный тип NBT %s" % tag_type)


def parse_nbt(raw: bytes) -> dict:
    """Разбирает корневой compound NBT (без gzip)."""
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError as exc:
            raise NBTError("не удалось распаковать gzip: %s" % exc) from None
    reader = _Reader(raw)
    kind = reader.unpack(">b")
    if kind != 10:
        raise NBTError("корневой тег NBT не compound")
    reader.string()
    root = reader.payload(kind)
    return root if isinstance(root, dict) else {}


def read_level(path) -> dict:
    """Читает level.dat: имя мира, версия, режим, hardcore и читы."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise NBTError("не удалось прочитать level.dat: %s" % exc) from None
    root = parse_nbt(raw)
    data = root.get("Data")
    if not isinstance(data, dict):
        data = root
    version = data.get("Version")
    version = version if isinstance(version, dict) else {}

    def as_int(value, default=0):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    name = data.get("LevelName")
    if not isinstance(name, str):
        name = ""
    version_name = version.get("Name")
    if not isinstance(version_name, str):
        version_name = ""
    return {
        "name": name,
        "version": version_name,
        "version_id": as_int(version.get("Id")),
        "data_version": as_int(data.get("DataVersion")),
        "hardcore": bool(as_int(data.get("hardcore"))),
        "cheats": bool(as_int(data.get("allowCommands"))),
        "game_type": as_int(data.get("GameType")),
        "last_played": as_int(data.get("LastPlayed")),
    }


def list_saves(instance_dir) -> list:
    """Список миров из <сборка>/saves, новые сверху."""
    saves = Path(instance_dir) / "saves"
    if not saves.is_dir():
        return []
    entries = []
    try:
        children = list(saves.iterdir())
    except OSError:
        return []
    for folder in children:
        if not folder.is_dir():
            # одиночные файлы (например, архив) пропускаем
            continue
        level = folder / "level.dat"
        icon = folder / "icon.png"
        try:
            mtime = (level if level.is_file() else folder).stat().st_mtime
        except OSError:
            mtime = 0.0
        info = {
            "name": folder.name,
            "folder": folder.name,
            "path": str(folder),
            "version": "",
            "version_id": 0,
            "hardcore": False,
            "cheats": False,
            "game_type": 0,
            "mtime": mtime,
            "last_played": 0,
            "icon": str(icon) if icon.is_file() else "",
            "error": "",
        }
        if level.is_file():
            try:
                data = read_level(level)
            except (NBTError, ValueError, OSError, struct.error) as exc:
                info["error"] = str(exc)
            else:
                info.update({
                    "name": data.get("name") or folder.name,
                    "version": data.get("version") or "",
                    "version_id": data.get("version_id") or 0,
                    "hardcore": bool(data.get("hardcore")),
                    "cheats": bool(data.get("cheats")),
                    "game_type": data.get("game_type") or 0,
                    "last_played": data.get("last_played") or 0,
                })
        else:
            info["error"] = "нет level.dat"
        entries.append(info)
    entries.sort(key=lambda item: (-float(item.get("mtime") or 0),
                                   str(item.get("name") or "").lower()))
    return entries


def game_mode_label(game_type) -> str:
    try:
        return GAME_MODES.get(int(game_type), "")
    except (TypeError, ValueError):
        return ""
