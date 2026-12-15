# -*- coding: utf-8 -*-
"""Чтение и запись графических настроек Minecraft (options.txt) сборки.

Файл хранит строки вида ``ключ:значение``. Модуль меняет только выбранные
ключи, сохраняя остальные строки и комментарии без изменений.
"""
from __future__ import annotations

from pathlib import Path

# Значения по умолчанию для новых/пустых options.txt (как в ванильном Minecraft).
DEFAULTS = {
    "renderDistance": "12",
    "simulationDistance": "12",
    "maxFps": "120",
    "enableVsync": "true",
    "graphicsMode": "1",
    "particles": "0",
    "renderClouds": '"true"',
    "entityDistanceScaling": "1.0",
    "mipmapLevels": "4",
}

# Порядок и подписи для интерфейса.
GRAPHICS_FIELDS = (
    ("renderDistance", "Дальность прорисовки"),
    ("simulationDistance", "Дальность симуляции"),
    ("maxFps", "Лимит FPS"),
    ("enableVsync", "Вертикальная синхронизация (VSync)"),
    ("graphicsMode", "Графика"),
    ("particles", "Частицы"),
    ("renderClouds", "Облака"),
    ("entityDistanceScaling", "Дальность сущностей"),
    ("mipmapLevels", "Детализация текстур (mipmap)"),
)


def options_path(instance_dir) -> Path:
    return Path(instance_dir) / "options.txt"


def read_raw(instance_dir) -> list:
    """Возвращает строки options.txt (или пустой список, если файла нет)."""
    path = options_path(instance_dir)
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(encoding).splitlines()
        except (UnicodeDecodeError, UnicodeError):
            continue
    return raw.decode("utf-8", errors="replace").splitlines()


def parse(lines: list) -> dict:
    result = {}
    for line in lines:
        if not line or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, _sep, value = line.partition(":")
        result[key.strip()] = value.strip()
    return result


def read(instance_dir) -> dict:
    """Текущие значения с подставленными значениями по умолчанию."""
    values = dict(DEFAULTS)
    values.update(parse(read_raw(instance_dir)))
    return values


def get(instance_dir, key: str) -> str:
    return read(instance_dir).get(key, DEFAULTS.get(key, ""))


def as_bool(value) -> bool:
    return str(value).strip().strip('"').lower() in ("true", "1", "yes", "on")


def as_float(value, fallback: float = 1.0) -> float:
    try:
        return float(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return fallback


def as_int(value, fallback: int = 0) -> int:
    try:
        return int(float(str(value).strip().strip('"')))
    except (TypeError, ValueError):
        return fallback


def write(instance_dir, updates: dict) -> Path:
    """Обновляет ключи в options.txt, сохраняя остальные строки.

    Если файла ещё нет, он создаётся. Возвращает путь к файлу.
    """
    path = options_path(instance_dir)
    lines = read_raw(instance_dir)
    pending = {str(key): str(value) for key, value in updates.items()}
    out = []
    for line in lines:
        if ":" in line and not line.lstrip().startswith("#"):
            key = line.partition(":")[0].strip()
            if key in pending:
                out.append("%s:%s" % (key, pending.pop(key)))
                continue
        out.append(line)
    for key, value in pending.items():
        out.append("%s:%s" % (key, value))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", "utf-8")
    return path
