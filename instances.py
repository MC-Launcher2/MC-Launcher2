# -*- coding: utf-8 -*-
"""Сборки (профили) Minecraft: отдельные папки для модов, миров и настроек."""
from __future__ import annotations

import re
import secrets
import shutil
from pathlib import Path

DEFAULT_ID = "default"
DEFAULT_NAME = "Основная"

LOADER_KEYS = ("vanilla", "fabric", "quilt", "forge", "neoforge")


def normalize_loader(value) -> str:
    """Приводит сохранённое значение к известному загрузчику."""
    key = str(value or "").strip().lower()
    return key if key in LOADER_KEYS else "vanilla"


_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def new_id() -> str:
    return secrets.token_hex(4)


def folder_name(name: str, taken: set) -> str:
    """Безопасное имя папки: транслит, только латиница/цифры, уникальное."""
    base = "".join(_TRANSLIT.get(ch, ch) for ch in name.lower())
    base = re.sub(r"[^a-z0-9._-]+", "-", base)
    base = re.sub(r"-{2,}", "-", base).strip("-._")[:40] or "instance"
    candidate = base
    index = 2
    while candidate.lower() in taken:
        candidate = "%s-%d" % (base, index)
        index += 1
    return candidate


def ensure(cfg: dict) -> list:
    """Гарантирует наличие списка сборок; мигрирует старый конфиг."""
    raw = cfg.get("instances")
    items = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                items.append(item)
    if not items:
        loader = normalize_loader(cfg.get("loader"))
        if loader == "vanilla" and cfg.get("fabric"):
            loader = "fabric"
        items = [{
            "id": DEFAULT_ID,
            "name": DEFAULT_NAME,
            "version": str(cfg.get("version") or ""),
            "loader": loader,
            "loader_version": str(cfg.get("loader_version")
                                  or cfg.get("fabric_loader") or ""),
            "fabric": loader == "fabric",
            "fabric_loader": (str(cfg.get("loader_version")
                                 or cfg.get("fabric_loader") or "")
                              if loader == "fabric" else ""),
            "dir": "",
        }]
    seen = set()
    for item in items:
        if item["id"] in seen:
            item["id"] = new_id()
        seen.add(item["id"])
        item.setdefault("name", "Сборка")
        item.setdefault("version", cfg.get("version") or "")
        item.setdefault("dir", "")
        # Старые конфиги хранили только флаг Fabric.
        stored = item.get("loader")
        if stored:
            loader = normalize_loader(stored)
        else:
            loader = "fabric" if item.get("fabric") else "vanilla"
        loader_version = str(item.get("loader_version")
                             or item.get("fabric_loader") or "")
        item["loader"] = loader
        item["loader_version"] = loader_version if loader != "vanilla" else ""
        # Дублируем в старые поля: конфиг остаётся читаемым прежними версиями.
        item["fabric"] = loader == "fabric"
        item["fabric_loader"] = (loader_version if loader == "fabric" else "")
        item["name"] = str(item["name"]).strip() or "Сборка"
        item["version"] = str(item["version"] or "")
        item["dir"] = str(item["dir"] or "")
    cfg["instances"] = items
    if cfg.get("active_instance") not in seen:
        cfg["active_instance"] = items[0]["id"]
    return items


def loader_of(instance: dict) -> str:
    """Загрузчик сборки с миграцией старых полей fabric."""
    if not instance:
        return "vanilla"
    if instance.get("loader"):
        return normalize_loader(instance.get("loader"))
    return "fabric" if instance.get("fabric") else "vanilla"


def loader_version_of(instance: dict) -> str:
    if not instance:
        return ""
    return str(instance.get("loader_version")
               or instance.get("fabric_loader") or "")


def active(cfg: dict):
    items = cfg.get("instances") or []
    active_id = cfg.get("active_instance")
    for item in items:
        if item.get("id") == active_id:
            return item
    return items[0] if items else None


def set_active(cfg: dict, instance_id: str):
    for item in cfg.get("instances") or []:
        if item.get("id") == instance_id:
            cfg["active_instance"] = instance_id
            return item
    return None


def instance_dir(game_dir, instance: dict) -> Path:
    root = Path(game_dir)
    rel = (instance or {}).get("dir") or ""
    return root if not rel else root / "instances" / rel


def count_mods(folder: Path) -> int:
    folder = Path(folder)
    if not folder.is_dir():
        return 0
    return sum(1 for path in folder.iterdir()
               if path.is_file() and (path.name.endswith(".jar")
                                      or path.name.endswith(".jar.disabled")))


def create(cfg: dict, game_dir, name: str, version: str,
           loader="vanilla", loader_version: str = "") -> dict:
    # Обратная совместимость: раньше пятым аргументом был флаг Fabric.
    if isinstance(loader, bool):
        loader_version = loader_version if loader else ""
        loader = "fabric" if loader else "vanilla"
    loader = normalize_loader(loader)
    name = (name or "").strip()
    version = (version or "").strip()
    if not name:
        raise ValueError("Введите название сборки.")
    if len(name) > 40:
        raise ValueError("Название не длиннее 40 символов.")
    if not version:
        raise ValueError("Выберите версию Minecraft.")
    items = cfg.get("instances") or []
    if any(item.get("name", "").casefold() == name.casefold() for item in items):
        raise ValueError("Сборка с таким названием уже есть.")
    root = Path(game_dir) / "instances"
    taken = {item.get("dir", "") for item in items}
    if root.is_dir():
        taken.update(path.name for path in root.iterdir() if path.is_dir())
    folder = folder_name(name, taken)
    instance = {
        "id": new_id(),
        "name": name,
        "version": version,
        "loader": loader,
        "loader_version": (loader_version or "") if loader != "vanilla" else "",
        "fabric": loader == "fabric",
        "fabric_loader": ((loader_version or "") if loader == "fabric"
                          else ""),
        "dir": folder,
    }
    (root / folder / "mods").mkdir(parents=True, exist_ok=True)
    items.append(instance)
    cfg["instances"] = items
    cfg["active_instance"] = instance["id"]
    return instance


INSTANCE_EXTRA_ITEMS = (
    "mods", "config", "saves", "resourcepacks", "shaderpacks", "scripts",
    "kubejs", "defaultconfigs", "options.txt", "optionsof.txt",
    "optionsshaders.txt", "servers.dat",
)


def copy_instance(cfg: dict, game_dir, instance_id: str, name: str = "",
                  loader=None, loader_version=None,
                  copy_files: bool = True) -> dict:
    """Копирует сборку: новая папка, настройки и (по желанию) файлы.

    loader=None — оставить загрузчик исходной сборки; loader_version=None —
    сохранить версию загрузчика, если загрузчик тот же, иначе «авто».
    """
    items = cfg.get("instances") or []
    source = None
    for item in items:
        if item.get("id") == instance_id:
            source = item
            break
    if source is None:
        raise ValueError("Сборка не найдена.")
    source_name = str(source.get("name") or "Сборка").strip() or "Сборка"
    new_name = (name or "").strip() or (source_name + " (копия)")
    if len(new_name) > 40:
        raise ValueError("Название не длиннее 40 символов.")
    if any(item.get("name", "").casefold() == new_name.casefold()
           for item in items):
        raise ValueError("Сборка с таким названием уже есть.")
    source_loader = loader_of(source)
    source_lv = loader_version_of(source)
    new_loader = normalize_loader(loader) if loader is not None else source_loader
    if new_loader == "vanilla":
        new_lv = ""
    elif loader_version is not None:
        new_lv = str(loader_version or "").strip()
    elif new_loader == source_loader:
        new_lv = source_lv
    else:
        new_lv = ""
    version = str(source.get("version") or "").strip()
    root = Path(game_dir) / "instances"
    taken = {item.get("dir", "") for item in items}
    if root.is_dir():
        taken.update(path.name for path in root.iterdir() if path.is_dir())
    folder = folder_name(new_name, taken)
    src_dir = instance_dir(game_dir, source)
    dest_dir = root / folder
    dest_dir.mkdir(parents=True, exist_ok=True)
    if copy_files:
        try:
            if not (source.get("dir") or ""):
                # Основная сборка хранится в корне .minecraft — копируем только
                # содержимое сборки, а не versions/libraries/assets.
                for item_name in INSTANCE_EXTRA_ITEMS:
                    origin = src_dir / item_name
                    target = dest_dir / item_name
                    if origin.is_dir():
                        shutil.copytree(origin, target, dirs_exist_ok=True)
                    elif origin.is_file():
                        shutil.copy2(origin, target)
            elif src_dir.is_dir():
                shutil.copytree(src_dir, dest_dir, dirs_exist_ok=True)
        except Exception:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise
    (dest_dir / "mods").mkdir(parents=True, exist_ok=True)
    instance = {
        "id": new_id(),
        "name": new_name,
        "version": version,
        "loader": new_loader,
        "loader_version": new_lv if new_loader != "vanilla" else "",
        "fabric": new_loader == "fabric",
        "fabric_loader": (new_lv if new_loader == "fabric" else ""),
        "dir": folder,
    }
    for key in ("memory_mb", "java_path", "jvm_args"):
        value = source.get(key)
        if value not in (None, ""):
            instance[key] = value
    items.append(instance)
    cfg["instances"] = items
    cfg["active_instance"] = instance["id"]
    return instance


def rename(cfg: dict, instance_id: str, name: str) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("Введите название сборки.")
    if len(name) > 40:
        raise ValueError("Название не длиннее 40 символов.")
    items = cfg.get("instances") or []
    target = None
    for item in items:
        if item.get("id") == instance_id:
            target = item
        elif item.get("name", "").casefold() == name.casefold():
            raise ValueError("Сборка с таким названием уже есть.")
    if target is None:
        raise ValueError("Сборка не найдена.")
    target["name"] = name
    return target


def remove(cfg: dict, game_dir, instance_id: str,
           delete_files: bool = False) -> dict:
    if instance_id == DEFAULT_ID:
        raise ValueError("Основную сборку удалить нельзя — её папка общая "
                         "с игрой.")
    items = cfg.get("instances") or []
    target = None
    for index, item in enumerate(items):
        if item.get("id") == instance_id:
            target = items.pop(index)
            break
    if target is None:
        raise ValueError("Сборка не найдена.")
    cfg["instances"] = items
    if cfg.get("active_instance") == instance_id:
        cfg["active_instance"] = items[0]["id"] if items else DEFAULT_ID
    folder = target.get("dir") or ""
    if delete_files and folder:
        shutil.rmtree(Path(game_dir) / "instances" / folder,
                      ignore_errors=True)
    return target
