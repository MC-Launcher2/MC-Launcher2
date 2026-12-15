# -*- coding: utf-8 -*-
"""Импорт модпаков Modrinth (.mrpack) в отдельную сборку."""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

USER_AGENT = "MC-Launcher/1.0 (local Minecraft launcher)"
MANIFEST = "modrinth.index.json"
LOADER_KEYS = (
    ("neoforge", "neoforge"),
    ("forge", "forge"),
    ("quilt-loader", "quilt"),
    ("fabric-loader", "fabric"),
)


class MrpackError(Exception):
    pass


def read_manifest(path) -> dict:
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as archive:
            if MANIFEST not in archive.namelist():
                raise MrpackError(
                    "В архиве нет modrinth.index.json — это не .mrpack")
            data = json.loads(archive.read(MANIFEST).decode("utf-8"))
    except MrpackError:
        raise
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise MrpackError("Не удалось прочитать модпак: %s" % exc) from exc
    dependencies = data.get("dependencies") or {}
    loader = "vanilla"
    loader_version = ""
    for key, name in LOADER_KEYS:
        if key in dependencies:
            loader = name
            loader_version = str(dependencies.get(key) or "")
            break
    version = str(dependencies.get("minecraft") or "")
    if not version:
        raise MrpackError("В модпаке не указана версия Minecraft")
    name = str(data.get("name") or path.stem).strip() or path.stem
    return {
        "name": name[:40],
        "version": version,
        "loader": loader,
        "loader_version": loader_version,
        "files": len(data.get("files") or []),
        "raw": data,
    }


def _safe_target(root: Path, relative: str) -> Path:
    relative = str(relative or "").replace("\\", "/")
    target = (root / relative).resolve()
    root = root.resolve()
    if target != root and root not in target.parents:
        raise MrpackError("Недопустимый путь в архиве: %s" % relative)
    return target


def _hash_file(path: Path, algorithm: str) -> str:
    digest = hashlib.new(algorithm)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _matches(path: Path, hashes: dict) -> bool:
    if not path.is_file():
        return False
    try:
        if hashes.get("sha512"):
            return _hash_file(path, "sha512").lower() == \
                str(hashes["sha512"]).lower()
        if hashes.get("sha1"):
            return _hash_file(path, "sha1").lower() == \
                str(hashes["sha1"]).lower()
        return True
    except OSError:
        return False


def _download(urls: list, dest: Path, hashes: dict, log=None) -> None:
    last_error = None
    temporary = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for url in urls or []:
        url = str(url or "")
        if not url.lower().startswith(("https://", "http://")):
            last_error = "неподдерживаемая ссылка"
            continue
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=120) as response, \
                    open(temporary, "wb") as handle:
                while True:
                    chunk = response.read(1 << 18)
                    if not chunk:
                        break
                    handle.write(chunk)
            if hashes.get("sha512"):
                actual = _hash_file(temporary, "sha512")
                if actual.lower() != str(hashes["sha512"]).lower():
                    raise MrpackError("sha512 не совпал: %s" % dest.name)
            elif hashes.get("sha1"):
                actual = _hash_file(temporary, "sha1")
                if actual.lower() != str(hashes["sha1"]).lower():
                    raise MrpackError("sha1 не совпал: %s" % dest.name)
            os.replace(str(temporary), str(dest))
            return
        except Exception as exc:  # noqa: BLE001 - пробуем следующее зеркало
            last_error = str(exc)
            try:
                temporary.unlink()
            except OSError:
                pass
    raise MrpackError("Не удалось скачать %s: %s"
                      % (dest.name, last_error or "нет ссылок"))


def _extract_overrides(archive: zipfile.ZipFile, root: Path,
                       prefix: str) -> int:
    count = 0
    for name in archive.namelist():
        if not name.startswith(prefix) or name.endswith("/"):
            continue
        relative = name[len(prefix):]
        target = _safe_target(root, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(name) as source, open(target, "wb") as handle:
            while True:
                chunk = source.read(1 << 18)
                if not chunk:
                    break
                handle.write(chunk)
        count += 1
    return count


def import_into(pack_path, instance_dir, progress=None, log=None) -> dict:
    """Распаковывает файлы модпака в папку сборки."""
    pack_path = Path(pack_path)
    instance_dir = Path(instance_dir)
    instance_dir.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(pack_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise MrpackError("Не удалось открыть .mrpack: %s" % exc) from exc
    with archive:
        try:
            data = json.loads(archive.read(MANIFEST).decode("utf-8"))
        except (KeyError, OSError, ValueError) as exc:
            raise MrpackError("Повреждён modrinth.index.json: %s"
                              % exc) from exc
        files = [item for item in (data.get("files") or [])
                 if isinstance(item, dict)]
        total = len(files)
        installed = skipped = 0
        failed = []
        for index, item in enumerate(files, 1):
            relative = str(item.get("path") or "").replace("\\", "/")
            if not relative:
                continue
            env = item.get("env") or {}
            if env.get("client") == "unsupported":
                skipped += 1
                continue
            if progress:
                progress(index, total, relative)
            try:
                target = _safe_target(instance_dir, relative)
            except MrpackError as exc:
                failed.append({"path": relative, "error": str(exc)})
                continue
            hashes = item.get("hashes") or {}
            if _matches(target, hashes):
                skipped += 1
                continue
            try:
                _download(item.get("downloads") or [], target, hashes,
                          log=log)
                installed += 1
                if log:
                    log("Установлен %s" % relative)
            except MrpackError as exc:
                failed.append({"path": relative, "error": str(exc)})
                if log:
                    log("Ошибка %s: %s" % (relative, exc))
        overrides = 0
        for prefix in ("overrides/", "client-overrides/"):
            try:
                overrides += _extract_overrides(archive, instance_dir, prefix)
            except (MrpackError, OSError) as exc:
                failed.append({"path": prefix, "error": str(exc)})
        return {"installed": installed, "skipped": skipped,
                "failed": failed, "overrides": overrides,
                "total": total}


LOADER_DEPENDENCY = {
    "fabric": "fabric-loader",
    "quilt": "quilt-loader",
    "forge": "forge",
    "neoforge": "neoforge",
}


EXPORT_EXTRA_DIRS = ("saves", "resourcepacks", "shaderpacks")


def export_pack(name: str, version: str, loader: str, loader_version: str,
                instance_dir, dest, progress=None, log=None,
                include=None) -> dict:
    """Собирает .mrpack из установленной сборки.

    Моды, найденные на Modrinth по sha1, попадают в files (со ссылками на
    скачивание); остальные jar, а также config/ и options.txt — в overrides.
    include — дополнительные каталоги верхнего уровня для overrides:
    saves (миры), resourcepacks (ресурспаки), shaderpacks (шейдеры).
    """
    import modrinth  # локальный импорт: mrpack не тянет сеть при импорте

    instance_dir = Path(instance_dir)
    dest = Path(dest)
    mods_dir = instance_dir / "mods"
    jars = sorted(path for path in mods_dir.iterdir()
                  if path.is_file() and path.name.endswith(".jar")) \
        if mods_dir.is_dir() else []
    hashes = {}
    for jar in jars:
        hashes[jar.name] = {
            "sha1": _hash_file(jar, "sha1").lower(),
            "sha512": _hash_file(jar, "sha512").lower(),
        }
    found = {}
    if jars:
        try:
            found = modrinth._post(
                "/version_files",
                {"hashes": [item["sha1"] for item in hashes.values()],
                 "algorithm": "sha1"}) or {}
        except Exception as exc:  # noqa: BLE001 - без сети моды уйдут в overrides
            if log:
                log("Modrinth недоступен (%s) — моды будут упакованы "
                    "в overrides." % exc)
            found = {}
    by_sha1 = {}
    for _digest, version_data in found.items():
        for file in (version_data or {}).get("files") or []:
            sha1 = str((file.get("hashes") or {}).get("sha1") or "").lower()
            if sha1:
                by_sha1[sha1] = file
    files = []
    override_jars = []
    total = len(jars) + 1
    for index, jar in enumerate(jars, 1):
        if progress:
            progress(index, total, jar.name)
        info = hashes[jar.name]
        remote = by_sha1.get(info["sha1"])
        url = str((remote or {}).get("url") or "")
        if remote and url.lower().startswith(("https://", "http://")):
            size = int(remote.get("size") or jar.stat().st_size)
            files.append({
                "path": "mods/" + jar.name,
                "hashes": {"sha1": info["sha1"],
                           "sha512": info["sha512"]},
                "env": {"client": "required", "server": "optional"},
                "downloads": [url],
                "fileSize": size,
            })
        else:
            override_jars.append(jar)
            if log:
                log("Мод не найден на Modrinth — в overrides: %s" % jar.name)
    loader = str(loader or "vanilla").lower()
    dependencies = {"minecraft": str(version)}
    dep_key = LOADER_DEPENDENCY.get(loader)
    if dep_key:
        dependencies[dep_key] = str(loader_version or "")
    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": "1.0.0",
        "name": str(name or "Сборка"),
        "summary": "Сборка, экспортированная из MC Launcher",
        "files": files,
        "dependencies": dependencies,
    }
    extra_dirs = []
    for item in include or ():
        key = str(item or "").strip().lower()
        if key in EXPORT_EXTRA_DIRS and key not in extra_dirs:
            extra_dirs.append(key)
    overrides = []
    for relative in ("config", "options.txt") + tuple(extra_dirs):
        source = instance_dir / relative
        if source.is_dir():
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    overrides.append(path)
        elif source.is_file():
            overrides.append(source)
    overrides.extend(override_jars)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".part")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST,
                             json.dumps(index, ensure_ascii=False, indent=2))
            written = set()
            for path in overrides:
                arcname = path.relative_to(instance_dir).as_posix()
                if arcname in written:
                    continue
                written.add(arcname)
                archive.write(path, "overrides/" + arcname)
        os.replace(str(temporary), str(dest))
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass
    if progress:
        progress(total, total, dest.name)
    return {"files": len(files), "overrides": len(overrides),
            "jars": len(jars), "unknown": len(override_jars),
            "extra": extra_dirs, "dest": str(dest)}
