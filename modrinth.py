# -*- coding: utf-8 -*-
"""Modrinth: поиск модов, установка с зависимостями, папка mods."""
from __future__ import annotations

import hashlib
import io
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api.modrinth.com/v2"
USER_AGENT = "MC-Launcher/1.0 (local Minecraft launcher)"
TIMEOUT = 25

SORTS = (("relevance", "По релевантности"),
         ("downloads", "По загрузкам"),
         ("newest", "Новые"),
         ("updated", "Обновлённые"))

_cache: dict = {}
_cache_lock = threading.Lock()


class ModrinthError(Exception):
    pass


def _get(path: str, params: dict | None = None) -> dict:
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = payload.get("description") or payload.get("error") or ""
        except Exception:  # noqa: BLE001
            pass
        raise ModrinthError(detail or "Modrinth ответил HTTP %s" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModrinthError("Нет связи с Modrinth: %s" % exc)


def _post(path: str, payload: dict) -> dict:
    url = API + path
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = payload.get("description") or payload.get("error") or ""
        except Exception:  # noqa: BLE001
            pass
        raise ModrinthError(detail or "Modrinth ответил HTTP %s" % exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ModrinthError("Нет связи с Modrinth: %s" % exc)


def _cached(key: str, loader) -> dict:
    with _cache_lock:
        if key in _cache:
            return _cache[key]
    value = loader()
    with _cache_lock:
        _cache[key] = value
    return value


def project(project_id: str) -> dict:
    return _cached("project:" + project_id,
                   lambda: _get("/project/" + urllib.parse.quote(project_id)))


def version_by_id(version_id: str) -> dict:
    return _cached("version:" + version_id,
                   lambda: _get("/version/" + urllib.parse.quote(version_id)))


def project_versions(project_id: str, game_version: str = "",
                     loader: str = "") -> list:
    key = "versions:%s:%s:%s" % (project_id, game_version, loader)
    params: dict = {}
    if game_version:
        params["game_versions"] = json.dumps([game_version])
    if loader:
        params["loaders"] = json.dumps([loader])
    return _cached(key, lambda: _get(
        "/project/%s/version" % urllib.parse.quote(project_id), params))


def search(query: str, game_version: str = "", loader: str = "",
           offset: int = 0, limit: int = 20, sort: str = "relevance",
           project_type: str = "mod"):
    facets = [["project_type:%s" % (project_type or "mod")]]
    if game_version:
        facets.append(["versions:%s" % game_version])
    if loader:
        facets.append(["categories:%s" % loader])
    data = _get("/search", {"query": query or "", "limit": limit,
                            "offset": offset, "index": sort,
                            "facets": json.dumps(facets)})
    return data.get("hits") or [], int(data.get("total_hits") or 0)


def primary_file(version: dict) -> dict | None:
    files = version.get("files") or []
    for file in files:
        if file.get("primary"):
            return file
    return files[0] if files else None


def pick_version(versions: list, prefer_stable: bool = False) -> dict | None:
    """Первый файл, при желании — без beta/alpha/rc в номере версии."""
    if not versions:
        return None
    if prefer_stable:
        for version in versions:
            text = str(version.get("version_number")
                       or version.get("name") or "").lower()
            if not re.search(r"(alpha|beta|rc|pre)", text):
                return version
    return versions[0]


def resolve(project_id: str, game_version: str, loader: str,
            root: dict | None = None, max_depth: int = 4,
            prefer_stable: bool = False) -> list:
    """Собирает список файлов для установки, включая обязательные зависимости."""
    plan: list = []
    seen: set = set()
    queue = [(project_id, None, 0)]
    while queue:
        pid, version_id, depth = queue.pop(0)
        if not pid or pid in seen or depth > max_depth:
            continue
        seen.add(pid)
        if version_id:
            version = version_by_id(version_id)
            compatible = (game_version in (version.get("game_versions") or [])
                          and (not loader
                               or loader in (version.get("loaders") or [])))
            if not compatible:
                versions = project_versions(pid, game_version, loader)
                chosen = pick_version(versions, prefer_stable)
                if chosen:
                    version = chosen
        else:
            versions = project_versions(pid, game_version, loader)
            chosen = pick_version(versions, prefer_stable)
            if chosen is None:
                if depth == 0:
                    raise ModrinthError(
                        "Нет версии для Minecraft %s%s"
                        % (game_version, (" / " + loader) if loader else ""))
                continue
            version = chosen
        file = primary_file(version)
        if not file:
            if depth == 0:
                raise ModrinthError("У этой версии мода нет файла")
            continue
        if depth == 0 and root:
            info = root
        else:
            try:
                info = project(pid)
            except ModrinthError:
                info = {}
        hashes = file.get("hashes") or {}
        plan.append({
            "project_id": pid,
            "slug": info.get("slug") or "",
            "title": info.get("title") or version.get("name") or pid,
            "version": version,
            "file": file,
            "filename": file.get("filename") or (pid + ".jar"),
            "url": file.get("url") or "",
            "size": int(file.get("size") or 0),
            "sha512": hashes.get("sha512") or "",
        })
        for dependency in version.get("dependencies") or []:
            if dependency.get("dependency_type") != "required":
                continue
            if dependency.get("project_id"):
                queue.append((dependency["project_id"],
                              dependency.get("version_id"), depth + 1))
    return plan


def download(url: str, dest: Path, sha512: str = "", log=None) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".part")
    digest = hashlib.sha512()
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, \
                open(temporary, "wb") as handle:
            while True:
                chunk = response.read(65536)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        temporary.unlink(missing_ok=True)
        raise ModrinthError("Не удалось скачать файл: %s" % exc)
    actual = digest.hexdigest()
    if sha512 and actual.lower() != sha512.lower():
        temporary.unlink(missing_ok=True)
        raise ModrinthError("Файл повреждён (sha512 не совпал)")
    if dest.exists():
        dest.unlink()
    temporary.replace(dest)
    if log:
        log("Скачан %s (%.1f МБ)" % (dest.name, dest.stat().st_size / 1048576.0))
    return dest


def install_plan(plan: list, mods_dir: Path, log=None) -> list:
    mods_dir = Path(mods_dir)
    mods_dir.mkdir(parents=True, exist_ok=True)
    installed = []
    for entry in plan:
        dest = mods_dir / entry["filename"]
        if dest.exists():
            if log:
                log("Уже установлен: %s" % dest.name)
            continue
        if log:
            log("Скачиваю %s…" % entry["filename"])
        download(entry["url"], dest, entry.get("sha512") or "", log=log)
        installed.append(entry)
    return installed


def _manifest_version(archive: zipfile.ZipFile) -> str:
    try:
        raw = archive.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
    except (KeyError, OSError):
        return ""
    match = re.search(r"(?mi)^Implementation-Version:\s*(.+)$", raw)
    return match.group(1).strip() if match else ""


def _toml_meta(text: str, archive: zipfile.ZipFile) -> dict:
    def field(name: str) -> str:
        match = re.search(
            r'(?mi)^\s*%s\s*=\s*["\']([^"\']*)["\']' % re.escape(name), text)
        return match.group(1).strip() if match else ""

    mod_id = field("modId")
    version = field("version")
    if not version or version.startswith("${"):
        version = _manifest_version(archive)
    return {
        "id": mod_id,
        "name": field("displayName") or mod_id,
        "version": version,
        "description": field("description"),
    }


def _fabric_meta(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if "fabric.mod.json" in names:
                return json.loads(archive.read("fabric.mod.json").decode("utf-8"))
            if "quilt.mod.json" in names:
                data = json.loads(archive.read("quilt.mod.json").decode("utf-8"))
                loader = data.get("quilt_loader") or {}
                meta = loader.get("metadata") or {}
                return {
                    "id": loader.get("id"),
                    "name": meta.get("name") or loader.get("id"),
                    "version": loader.get("version"),
                    "description": meta.get("description"),
                }
            for name in ("META-INF/neoforge.mods.toml",
                         "META-INF/mods.toml"):
                if name in names:
                    text = archive.read(name).decode("utf-8", "replace")
                    meta = _toml_meta(text, archive)
                    if meta.get("id"):
                        return meta
    except (zipfile.BadZipFile, OSError, ValueError, KeyError):
        pass
    return {}


def installed_mods(mods_dir: Path) -> list:
    """Список модов в папке: имя, версия, id, путь, включён ли."""
    mods_dir = Path(mods_dir)
    result = []
    if not mods_dir.is_dir():
        return result
    for path in sorted(mods_dir.iterdir()):
        if not path.is_file():
            continue
        name = path.name
        if name.endswith(".jar"):
            enabled = True
        elif name.endswith(".jar.disabled"):
            enabled = False
        else:
            continue
        meta = _fabric_meta(path)
        result.append({
            "path": path,
            "filename": name,
            "enabled": enabled,
            "id": str(meta.get("id") or ""),
            "name": str(meta.get("name") or name.replace(".jar.disabled", "")
                        .replace(".jar", "")),
            "version": str(meta.get("version") or ""),
            "description": str(meta.get("description") or ""),
        })
    result.sort(key=lambda mod: (mod["name"] or "").lower())
    return result


def file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_updates(paths: list, game_version: str, loader: str) -> list:
    """Ищет обновления установленных модов через Modrinth.

    Возвращает список словарей: путь, текущая и новая версия, файл обновления.
    Файлы, которых нет в базе Modrinth, пропускаются.
    """
    by_hash: dict = {}
    for raw in paths:
        path = Path(raw)
        if not path.is_file():
            continue
        try:
            by_hash[file_sha1(path)] = path
        except OSError:
            continue
    if not by_hash:
        return []
    hashes = list(by_hash)
    payload = {"hashes": hashes, "algorithm": "sha1"}
    if game_version:
        payload["game_versions"] = [game_version]
    if loader:
        payload["loaders"] = [loader]
    current = _post("/version_files", {"hashes": hashes,
                                       "algorithm": "sha1"})
    latest = _post("/version_files/update", payload)
    result = []
    for digest, version in (latest or {}).items():
        key = digest.lower()
        path = by_hash.get(key)
        if path is None:
            for original, candidate in by_hash.items():
                if original.lower() == key:
                    path = candidate
                    break
        if path is None:
            continue
        now = (current or {}).get(digest) or (current or {}).get(key)
        if now is not None and now.get("id") == version.get("id"):
            continue
        file = primary_file(version)
        if not file:
            continue
        result.append({
            "path": path,
            "project_id": version.get("project_id") or "",
            "name": now.get("name") if now else path.stem,
            "version_now": (now or {}).get("version_number") or "",
            "version_new": version.get("version_number") or "",
            "version": version,
            "file": file,
        })
    result.sort(key=lambda entry: str(entry["name"]).lower())
    return result


def update_mod(entry: dict, mods_dir: Path, log=None) -> Path:
    """Скачивает новую версию мода и убирает старый файл."""
    mods_dir = Path(mods_dir)
    file = entry.get("file") or {}
    url = file.get("url") or ""
    filename = file.get("filename") or ""
    if not url or not filename:
        raise ModrinthError("У обновления нет файла для скачивания")
    old_path = Path(entry["path"])
    old_name = old_path.name
    disabled = old_name.endswith(".jar.disabled")
    new_name = filename if not disabled or filename.endswith(".disabled") \
        else filename + ".disabled"
    target = mods_dir / new_name
    hashes = file.get("hashes") or {}
    if log:
        log("Обновляю %s…" % (entry.get("name") or old_name))
    download(url, target, hashes.get("sha512") or "", log=log)
    if old_path != target and old_path.exists():
        try:
            old_path.unlink()
        except OSError:
            pass
    return target


def set_enabled(path: Path, enabled: bool) -> Path:
    path = Path(path)
    name = path.name
    if enabled and name.endswith(".jar.disabled"):
        target = path.with_name(name[:-len(".disabled")])
        path.rename(target)
        return target
    if not enabled and name.endswith(".jar"):
        target = path.with_name(name + ".disabled")
        path.rename(target)
        return target
    return path


def remove_project(mods_dir: Path, slug: str) -> int:
    """Удаляет ранее установленные файлы мода (по id из fabric.mod.json)."""
    removed = 0
    for mod in installed_mods(mods_dir):
        if mod["id"] and mod["id"].lower() == slug.lower():
            try:
                mod["path"].unlink()
                removed += 1
            except OSError:
                pass
    return removed


def fetch_icon(icon_url: str, cache_dir: Path, key: str):
    """Скачивает иконку и конвертирует в PNG (если доступен Pillow)."""
    if not icon_url:
        return None
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key) or "icon"
    dest = cache_dir / (safe + ".png")
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    request = urllib.request.Request(icon_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    try:
        from PIL import Image  # необязательная зависимость: только для иконок
        image = Image.open(io.BytesIO(raw)).convert("RGBA")
        image.thumbnail((64, 64))
        image.save(dest, "PNG")
        return dest
    except Exception:  # noqa: BLE001
        pass
    if raw.startswith(b"\x89PNG"):
        dest.write_bytes(raw)
        return dest
    return None


def fetch_icons(hits: list, cache_dir: Path) -> dict:
    """Скачивает иконки результатов параллельно; возвращает {project_id: Path}."""
    def one(hit):
        try:
            path = fetch_icon(hit.get("icon_url"), cache_dir,
                              hit.get("project_id") or "icon")
            return hit.get("project_id"), path
        except Exception:  # noqa: BLE001
            return hit.get("project_id"), None

    result = {}
    if not hits:
        return result
    with ThreadPoolExecutor(max_workers=8) as pool:
        for project_id, path in pool.map(one, hits):
            if project_id and path:
                result[project_id] = path
    return result


def installed_icons(mods: list, cache_dir: Path) -> dict:
    """Иконки уже установленных модов по их файлам.

    Определяет проект Modrinth по sha1 файла и возвращает
    {str(путь к моду): Path к иконке в кэше}. Моды не из Modrinth
    просто пропускаются.
    """
    by_hash = {}
    by_path = {}
    for mod in mods:
        path = Path(mod["path"])
        try:
            digest = file_sha1(path).lower()
        except OSError:
            continue
        by_hash[digest] = path
        by_path[path] = digest
    if not by_hash:
        return {}
    try:
        found = _post("/version_files", {"hashes": list(by_hash),
                                         "algorithm": "sha1"}) or {}
    except Exception:  # noqa: BLE001 - иконки не критичны
        return {}
    project_by_path = {}
    for digest, version in found.items():
        path = by_hash.get(str(digest).lower())
        project_id = (version or {}).get("project_id")
        if path is not None and project_id:
            project_by_path[path] = project_id
    if not project_by_path:
        return {}
    ids = sorted(set(project_by_path.values()))
    try:
        projects = _get("/projects", {"ids": json.dumps(ids)}) or []
    except Exception:  # noqa: BLE001
        return {}
    hits = []
    for item in projects:
        project_id = item.get("id") or item.get("project_id")
        if project_id:
            hits.append({"project_id": project_id,
                         "icon_url": item.get("icon_url")})
    icons = fetch_icons(hits, cache_dir)
    result = {}
    for path, project_id in project_by_path.items():
        icon = icons.get(project_id)
        if icon:
            result[str(path)] = icon
    return result
