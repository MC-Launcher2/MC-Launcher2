# -*- coding: utf-8 -*-
"""Проверка целостности файлов версии и починка недостающего."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import core

KIND_NAMES = {
    "client": "клиент",
    "library": "библиотеки",
    "native": "нативы",
    "asset_index": "индекс ресурсов",
    "log": "лог-конфиг",
    "assets": "ресурсы",
}


class IntegrityError(Exception):
    pass


def _ok(path: Path, size, hash_check: str = "") -> bool:
    try:
        if not path.is_file():
            return False
        actual = path.stat().st_size
        if size is not None and int(size) != actual:
            return False
        if hash_check:
            digest = hashlib.new("sha1")
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            return digest.hexdigest().lower() == hash_check.lower()
        return True
    except OSError:
        return False


def _features() -> dict:
    return {
        "is_demo_user": False,
        "has_custom_resolution": False,
        "has_quick_plays_support": False,
        "is_quick_play_singleplayer": False,
        "is_quick_play_multiplayer": False,
        "is_quick_play_realms": False,
    }


def _scan_profile(launcher, version_id: str, progress=None) -> dict:
    data = launcher.load_version(version_id)
    root = Path(launcher.root)
    missing = []
    checked = 0

    def add(kind, url, path, size=None, sha1=None, hash_check=False):
        nonlocal checked
        checked += 1
        if _ok(path, size, sha1 if hash_check else ""):
            return
        missing.append({
            "kind": kind,
            "url": url or "",
            "path": str(path),
            "size": int(size) if size is not None else None,
            "sha1": sha1 or "",
        })

    client = (data.get("downloads") or {}).get("client") or {}
    base_id = data.get("_base_id") or version_id
    if client:
        add("client", client.get("url"),
            root / "versions" / base_id / (base_id + ".jar"),
            client.get("size"), client.get("sha1"), hash_check=True)

    features = _features()
    for lib in data.get("libraries") or []:
        if not core.rules_allow(lib.get("rules"), features):
            continue
        downloads = lib.get("downloads") or {}
        artifact = downloads.get("artifact")
        if artifact:
            add("library", artifact.get("url"),
                root / "libraries" / artifact["path"],
                artifact.get("size"), artifact.get("sha1"), hash_check=True)
        elif lib.get("name") and lib.get("url"):
            relative = core.maven_path(lib["name"])
            add("library", lib["url"].rstrip("/") + "/" + relative,
                root / "libraries" / relative,
                lib.get("size"), lib.get("sha1"), hash_check=True)
        natives = lib.get("natives") or {}
        classifier = natives.get("windows")
        if classifier:
            classifier = classifier.replace(
                "${arch}", "64" if sys.maxsize > 2 ** 32 else "32")
            info = (downloads.get("classifiers") or {}).get(classifier)
            if info:
                add("native", info.get("url"),
                    root / "libraries" / info["path"],
                    info.get("size"), info.get("sha1"), hash_check=True)

    index_info = data.get("assetIndex") or {}
    index_path = None
    if index_info:
        index_id = index_info.get("id")
        index_path = root / "assets" / "indexes" / (str(index_id) + ".json")
        add("asset_index", index_info.get("url"), index_path,
            index_info.get("size"), index_info.get("sha1"),
            hash_check=True)

    logging_cfg = (data.get("logging") or {}).get("client") or {}
    log_file = logging_cfg.get("file") or {}
    if log_file.get("url"):
        log_path = root / "assets" / "log_configs" / str(log_file.get("id"))
        add("log", log_file.get("url"), log_path, log_file.get("size"),
            log_file.get("sha1"), hash_check=True)

    if index_path is not None and index_path.is_file():
        try:
            index = json.loads(index_path.read_text("utf-8"))
        except (OSError, ValueError):
            index = {}
        objects = index.get("objects") or {}
        for number, (_name, obj) in enumerate(objects.items(), 1):
            digest = str(obj.get("hash") or "")
            if not digest:
                continue
            path = root / "assets" / "objects" / digest[:2] / digest
            add("assets", "%s/%s/%s" % (core.RESOURCES_URL, digest[:2],
                                        digest),
                path, obj.get("size"), digest, hash_check=True)
            if progress and number % 500 == 0:
                progress(number, len(objects), "Проверяю ресурсы…")

    by_kind = {}
    for item in missing:
        info = by_kind.setdefault(item["kind"],
                                  {"count": 0, "bytes": 0})
        info["count"] += 1
        info["bytes"] += int(item["size"] or 0)
    return {
        "version_id": version_id,
        "checked": checked,
        "missing": missing,
        "missing_count": len(missing),
        "missing_bytes": sum(int(item["size"] or 0) for item in missing),
        "by_kind": by_kind,
    }


def scan(launcher, version_id: str, progress=None) -> dict:
    try:
        return _scan_profile(launcher, version_id, progress)
    except core.LauncherError as exc:
        raise IntegrityError(str(exc)) from exc
    except OSError as exc:
        raise IntegrityError("Не удалось прочитать файлы: %s" % exc) from exc


def _download_entries(entries: list, progress=None,
                      log=None) -> tuple:
    failures = []
    succeeded = 0
    total = len(entries)
    for index, item in enumerate(entries, 1):
        path = Path(item["path"])
        if progress:
            progress(index, total, path.name)
        if log:
            log("Скачиваю %s…" % path.name)
        try:
            if not item.get("url"):
                raise IntegrityError("нет ссылки для скачивания")
            core.download_file(item["url"], path, item.get("size"),
                               item.get("sha1") or None)
            succeeded += 1
        except Exception as exc:  # noqa: BLE001 - показываем пользователю
            failures.append({"path": str(path), "error": str(exc)})
            if log:
                log("Не удалось: %s — %s" % (path.name, exc))
    return succeeded, failures


def repair(launcher, version_id: str, progress=None, log=None) -> dict:
    """Проверяет, скачивает отсутствующее и проверяет заново."""
    before = scan(launcher, version_id)
    attempted = set()
    failures = []
    downloaded = 0
    report = before
    for _round in range(3):
        todo = [item for item in report["missing"]
                if item["path"] not in attempted]
        if not todo:
            break
        for item in todo:
            attempted.add(item["path"])
        succeeded, problems = _download_entries(todo, progress, log)
        downloaded += succeeded
        failures.extend(problems)
        report = scan(launcher, version_id)
    return {
        "before": before,
        "after": report,
        "downloaded": downloaded,
        "failed": failures,
    }


def _matches_profile(loader: str, ident: str, game_version: str,
                     loader_version: str) -> bool:
    name = ident.lower()
    version = (loader_version or "").lower()
    if loader == "fabric":
        return "fabric-loader" in name and (not version or version in name)
    if loader == "quilt":
        return "quilt-loader" in name and (not version or version in name)
    if loader == "forge":
        return ("forge" in name and "neoforge" not in name
                and (not version or version in name))
    if loader == "neoforge":
        legacy = version.startswith(game_version.lower() + "-")
        if "neoforge" in name:
            return not version or version in name
        return ("forge" in name and legacy
                and (not version or version in name))
    return False


def find_loader_profile(root, loader: str, game_version: str,
                        loader_version: str = "") -> str:
    """Ищет установленный профиль загрузчика без запуска установщика."""
    loader = (loader or "vanilla").lower()
    if loader in ("", "vanilla"):
        return game_version
    root = Path(root)
    versions = root / "versions"
    if not versions.is_dir():
        return ""
    candidates = []
    if loader == "fabric" and loader_version:
        candidates.append("fabric-loader-%s-%s"
                          % (loader_version, game_version))
    elif loader == "quilt" and loader_version:
        candidates.append("quilt-loader-%s-%s"
                          % (loader_version, game_version))
    elif loader in ("forge", "neoforge") and loader_version:
        version = loader_version
        if loader == "neoforge" and not version.startswith(
                game_version + "-"):
            candidates.append("neoforge-%s" % version)
        else:
            suffix = version[len(game_version) + 1:] \
                if version.startswith(game_version + "-") else version
            candidates.append("%s-forge-%s" % (game_version, suffix))
    for profile_id in candidates:
        path = versions / profile_id / (profile_id + ".json")
        if path.is_file():
            return profile_id
    best = None
    for folder in versions.iterdir():
        if not folder.is_dir():
            continue
        candidate = folder / (folder.name + ".json")
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("inheritsFrom") != game_version:
            continue
        ident = str(data.get("id") or folder.name)
        if not _matches_profile(loader, ident, game_version, loader_version):
            continue
        try:
            stamp = folder.stat().st_mtime
        except OSError:
            stamp = 0
        if best is None or stamp > best[0]:
            best = (stamp, folder.name)
    return best[1] if best else ""
