# -*- coding: utf-8 -*-
"""Оптимизационные моды: готовые наборы для каждого загрузчика."""
from __future__ import annotations

from pathlib import Path

import modrinth

# (slug проекта Modrinth, отображаемое имя, id мода для проверки)
PRESETS = {
    "fabric": (
        ("sodium", "Sodium", "sodium"),
        ("lithium", "Lithium", "lithium"),
        ("ferrite-core", "FerriteCore", "ferritecore"),
        ("krypton", "Krypton", "krypton"),
    ),
    "quilt": (
        ("sodium", "Sodium", "sodium"),
        ("lithium", "Lithium", "lithium"),
        ("ferrite-core", "FerriteCore", "ferritecore"),
        ("krypton", "Krypton", "krypton"),
    ),
    "forge": (
        ("embeddium", "Embeddium", "embeddium"),
        ("ferrite-core", "FerriteCore", "ferritecore"),
        ("modernfix", "ModernFix", "modernfix"),
    ),
    "neoforge": (
        ("sodium", "Sodium", "sodium"),
        ("ferrite-core", "FerriteCore", "ferritecore"),
        ("modernfix", "ModernFix", "modernfix"),
    ),
}

# Большой набор для кнопки FPS+: всё, что реально влияет на частоту кадров,
# загрузку чанков, память и время запуска. Список намеренно шире базового —
# если для выбранной версии мода нет, он просто пропускается.
_FPS_FABRIC = (
    ("sodium", "Sodium", "sodium"),
    ("lithium", "Lithium", "lithium"),
    ("ferrite-core", "FerriteCore", "ferritecore"),
    ("krypton", "Krypton", "krypton"),
    ("modernfix", "ModernFix", "modernfix"),
    ("entityculling", "Entity Culling", "entityculling"),
    ("immediatelyfast", "ImmediatelyFast", "immediatelyfast"),
    ("clumps", "Clumps", "clumps"),
    ("noisium", "Noisium", "noisium"),
    ("badoptimizations", "BadOptimizations", "badoptimizations"),
    ("dynamic-fps", "Dynamic FPS", "dynamic-fps"),
    ("sodium-extra", "Sodium Extra", "sodium-extra"),
)

_FPS_FORGE = (
    ("embeddium", "Embeddium", "embeddium"),
    ("ferrite-core", "FerriteCore", "ferritecore"),
    ("modernfix", "ModernFix", "modernfix"),
    ("entityculling", "Entity Culling", "entityculling"),
    ("immediatelyfast", "ImmediatelyFast", "immediatelyfast"),
    ("clumps", "Clumps", "clumps"),
    ("memoryleakfix", "Memory Leak Fix", "memoryleakfix"),
    ("canary", "Canary", "canary"),
    ("radium", "Radium", "radium"),
    ("saturn", "Saturn", "saturn"),
    ("dynamic-fps", "Dynamic FPS", "dynamic-fps"),
    ("fastload", "FastLoad", "fastload"),
    ("embeddiumplus", "Embeddium Plus", "embeddiumplus"),
)

_FPS_NEOFORGE = (
    ("sodium", "Sodium", "sodium"),
    ("lithium", "Lithium", "lithium"),
    ("ferrite-core", "FerriteCore", "ferritecore"),
    ("modernfix", "ModernFix", "modernfix"),
    ("entityculling", "Entity Culling", "entityculling"),
    ("immediatelyfast", "ImmediatelyFast", "immediatelyfast"),
    ("clumps", "Clumps", "clumps"),
    ("memoryleakfix", "Memory Leak Fix", "memoryleakfix"),
    ("dynamic-fps", "Dynamic FPS", "dynamic-fps"),
    ("fastload", "FastLoad", "fastload"),
    ("saturn", "Saturn", "saturn"),
    ("embeddiumplus", "Embeddium Plus", "embeddiumplus"),
)

# Настройки графики для новой сборки FPS+: меньше нагрузки на CPU и без
# привязки к VSync. Не перезаписывают уже существующий options.txt.
FPS_OPTIONS = (
    ("renderDistance", "8"),
    ("simulationDistance", "6"),
    ("enableVsync", "false"),
    ("maxFps", "120"),
    ("particles", "2"),
    ("renderClouds", '"false"'),
    ("graphicsMode", "0"),
    ("entityDistanceScaling", "0.75"),
    ("mipmapLevels", "4"),
)


def write_fps_options(instance_dir) -> bool:
    """Пишет стартовые настройки графики в новую сборку FPS+."""
    path = Path(instance_dir) / "options.txt"
    if path.exists():
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join("%s:%s" % item for item in FPS_OPTIONS) + "\n",
            "utf-8")
    except OSError:
        return False
    return True

FPS_PRESETS = {
    "fabric": _FPS_FABRIC,
    "quilt": _FPS_FABRIC,
    "forge": _FPS_FORGE,
    "neoforge": _FPS_NEOFORGE,
}

LOADER_FALLBACKS = {
    "fabric": ("fabric",),
    "quilt": ("quilt", "fabric"),
    "forge": ("forge", "neoforge"),
    "neoforge": ("neoforge", "forge"),
}


def presets(loader: str) -> tuple:
    return PRESETS.get(loader or "vanilla", ())


def fps_presets(loader: str) -> tuple:
    """Расширенный набор оптимизации для кнопки FPS+."""
    return FPS_PRESETS.get(loader or "vanilla", ())


def installed_ids(mods_dir: Path) -> set:
    try:
        mods = modrinth.installed_mods(mods_dir)
    except OSError:
        return set()
    return {str(item.get("id") or "").lower() for item in mods
            if item.get("enabled")}


def build_plan(loader: str, game_version: str, items=None,
               log=None) -> dict:
    """Подбирает файлы модов под версию и загрузчик, без скачивания.

    Возвращает {'plans': [...], 'missing': [...]}; элементы ``plans`` уже
    включают обязательные зависимости.
    """
    source = presets(loader) if items is None else tuple(items)
    if not source:
        raise modrinth.ModrinthError(
            "Оптимизация доступна для Fabric, Quilt, Forge и NeoForge")
    keys = LOADER_FALLBACKS.get(loader, (loader,))
    plans = []
    seen = set()
    missing = []
    for slug, title, _mod_id in source:
        entries = None
        last_error = None
        for key in keys:
            try:
                candidate = modrinth.resolve(slug, game_version, key,
                                             prefer_stable=True)
            except modrinth.ModrinthError as exc:
                last_error = exc
                continue
            if candidate:
                entries = candidate
                break
        if not entries:
            reason = ("нет версии для %s" % game_version)
            if last_error:
                reason = str(last_error)
            missing.append({"slug": slug, "title": title,
                            "reason": reason})
            if log:
                log("Пропущен %s: %s" % (title, reason))
            continue
        for entry in entries:
            key = entry.get("project_id") or entry.get("slug")
            if key in seen:
                continue
            seen.add(key)
            plans.append(entry)
    return {"plans": plans, "missing": missing}


def install(loader: str, game_version: str, mods_dir: Path,
            log=None, items=None) -> dict:
    """Ставит весь набор, включая обязательные зависимости.

    ``items`` позволяет поставить расширенный набор FPS+ вместо базового.
    Возвращает {'installed': [...], 'missing': [...], 'skipped': [...]}.
    """
    built = build_plan(loader, game_version, items=items, log=log)
    installed = modrinth.install_plan(built["plans"], mods_dir, log=log)
    return {"installed": installed, "missing": built["missing"],
            "skipped": [entry for entry in built["plans"]
                        if entry not in installed]}
