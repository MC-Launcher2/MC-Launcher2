# -*- coding: utf-8 -*-
"""CurseForge: поиск, файлы и установка модов через официальное API.

Для работы нужен бесплатный API-ключ CurseForge:
https://console.curseforge.com/?#/api-keys
Ключ хранится в config.json как ``curseforge_api_key`` или в переменной
окружения ``CURSEFORGE_API_KEY``. Без ключа поиск недоступен.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import core

API_BASE = "https://api.curseforge.com/v1"
GAME_ID = 432
CLASS_ID = 6
USER_AGENT = "MC-Launcher/1.1 (local Minecraft launcher)"
TIMEOUT = 30

LOADER_TYPES = {
    "forge": 1,
    "fabric": 4,
    "quilt": 5,
    "neoforge": 6,
}
SORT_FIELDS = {
    "relevance": 2,
    "downloads": 6,
    "updated": 3,
    "newest": 11,
    "follows": 2,
}
RELATION_REQUIRED = 3

_API_KEY = ""


class CurseForgeError(Exception):
    pass


def configure(api_key: str = "", base: str = "") -> None:
    global _API_KEY, API_BASE
    _API_KEY = (api_key or "").strip()
    if base:
        API_BASE = base.rstrip("/")


def api_key() -> str:
    return (_API_KEY or os.environ.get("CURSEFORGE_API_KEY") or "").strip()


def has_key() -> bool:
    return bool(api_key())


def _request(path: str, params: dict | None = None) -> dict:
    key = api_key()
    if not key:
        raise CurseForgeError(
            "Для CurseForge нужен API-ключ. Получите его на "
            "console.curseforge.com и вставьте в поле слева.")
    url = API_BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(
            {name: value for name, value in params.items()
             if value not in (None, "")})
    request = urllib.request.Request(url, headers={
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
        "x-api-key": key,
    })
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        if exc.code == 403:
            raise CurseForgeError(
                "CurseForge отклонил API-ключ (403). Проверьте ключ.") \
                from exc
        if exc.code == 429:
            raise CurseForgeError(
                "CurseForge временно ограничил запросы (429). "
                "Повторите через минуту.") from exc
        raise CurseForgeError("CurseForge API: HTTP %s %s"
                              % (exc.code, detail)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CurseForgeError("CurseForge недоступен: %s" % exc) from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise CurseForgeError("CurseForge вернул некорректный ответ") from exc
    if not isinstance(data, dict):
        raise CurseForgeError("CurseForge вернул некорректный ответ")
    return data


def _hit(item: dict) -> dict:
    authors = item.get("authors") or []
    author = ""
    if authors and isinstance(authors[0], dict):
        author = str(authors[0].get("name") or "")
    logo = item.get("logo") or {}
    categories = [str(cat.get("name") or "")
                  for cat in (item.get("categories") or [])
                  if isinstance(cat, dict)]
    return {
        "project_id": str(item.get("id") or ""),
        "slug": str(item.get("slug") or item.get("id") or ""),
        "title": str(item.get("name") or item.get("slug") or ""),
        "description": str(item.get("summary") or ""),
        "downloads": int(item.get("downloadCount") or 0),
        "author": author,
        "icon_url": str(logo.get("thumbnailUrl") or logo.get("url") or ""),
        "categories": categories,
        "source": "curseforge",
    }


def search(query: str, game_version: str = "", loader: str = "",
           offset: int = 0, limit: int = 20,
           sort: str = "relevance") -> tuple:
    params = {
        "gameId": GAME_ID,
        "classId": CLASS_ID,
        "searchFilter": query or "",
        "sortField": SORT_FIELDS.get(sort, 2),
        "sortOrder": "desc",
        "index": max(0, int(offset)),
        "pageSize": max(1, min(int(limit), 50)),
    }
    if game_version:
        params["gameVersion"] = game_version
    loader_type = LOADER_TYPES.get((loader or "").lower())
    if loader_type:
        params["modLoaderType"] = loader_type
    data = _request("/mods/search", params)
    hits = [_hit(item) for item in (data.get("data") or [])
            if isinstance(item, dict) and item.get("id")]
    pagination = data.get("pagination") or {}
    total = int(pagination.get("totalCount")
                or pagination.get("totalResultCount") or len(hits))
    return hits, total


def project(project_id) -> dict:
    data = _request("/mods/%s" % urllib.parse.quote(str(project_id)))
    item = data.get("data")
    if not isinstance(item, dict):
        raise CurseForgeError("Мод CurseForge не найден")
    return item


def files(project_id, game_version: str = "", loader: str = "") -> list:
    params = {"pageSize": 50}
    if game_version:
        params["gameVersion"] = game_version
    loader_type = LOADER_TYPES.get((loader or "").lower())
    if loader_type:
        params["modLoaderType"] = loader_type
    data = _request("/mods/%s/files" % urllib.parse.quote(str(project_id)),
                    params)
    return [item for item in (data.get("data") or [])
            if isinstance(item, dict) and item.get("id")]


def pick_file(files_list: list, prefer_stable: bool = True):
    if not files_list:
        return None
    candidates = list(files_list)
    if prefer_stable:
        stable = [item for item in candidates
                  if int(item.get("releaseType") or 0) == 1]
        if stable:
            candidates = stable
    candidates.sort(key=lambda item: str(item.get("fileDate")
                                         or item.get("uploadedAt") or ""),
                    reverse=True)
    return candidates[0]


def _sha1(file_data: dict) -> str:
    for item in file_data.get("hashes") or []:
        if int(item.get("algo") or 0) == 1:
            return str(item.get("value") or "").lower()
    return ""


def download_url(project_id, file_id) -> str:
    data = _request("/mods/%s/files/%s/download-url"
                    % (urllib.parse.quote(str(project_id)),
                       urllib.parse.quote(str(file_id))))
    url = data.get("data")
    return str(url or "")


def _filename(name: str) -> str:
    name = str(name or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^\w\s.()\[\]+@,$!='-]", "_", name,
                  flags=re.UNICODE).strip()
    return name or "mod.jar"


def _entry(mod: dict, file_data: dict) -> dict:
    project_id = str(mod.get("id") or "")
    file_id = str(file_data.get("id") or "")
    url = str(file_data.get("downloadUrl") or "")
    if not url:
        url = download_url(project_id, file_id)
    name = str(file_data.get("displayName")
               or file_data.get("fileName") or file_id)
    return {
        "title": str(mod.get("name") or mod.get("slug") or project_id),
        "slug": str(mod.get("slug") or project_id),
        "project_id": project_id,
        "source": "curseforge",
        "filename": _filename(file_data.get("fileName") or name),
        "url": url,
        "sha1": _sha1(file_data),
        "size": int(file_data.get("fileLength") or 0),
        "version": {
            "id": file_id,
            "version_number": name,
        },
        "_file_id": file_id,
    }


def resolve(project_id, game_version: str, loader: str,
            root: dict | None = None) -> list:
    """Возвращает [мод, обязательные зависимости…] для установки."""
    loader = (loader or "").lower()
    plan = []
    seen = set()
    queue = [str(project_id)]
    while queue:
        mod_id = queue.pop(0)
        if mod_id in seen:
            continue
        seen.add(mod_id)
        if len(plan) >= 40:
            raise CurseForgeError("Слишком много зависимостей у мода")
        mod = project(mod_id)
        if not isinstance(mod, dict):
            raise CurseForgeError("Не удалось прочитать мод CurseForge")
        candidate = pick_file(files(mod_id, game_version, loader))
        if candidate is None:
            title = mod.get("name") or mod.get("slug") or mod_id
            raise CurseForgeError(
                "У «%s» нет файла для Minecraft %s%s"
                % (title, game_version,
                   (" / " + loader) if loader else ""))
        entry = _entry(mod, candidate)
        plan.append(entry)
        for dependency in candidate.get("dependencies") or []:
            if int(dependency.get("relationType") or 0) != RELATION_REQUIRED:
                continue
            dep_id = str(dependency.get("modId") or "")
            if dep_id and dep_id not in seen:
                queue.append(dep_id)
    return plan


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
        if not entry.get("url"):
            raise CurseForgeError(
                "У «%s» нет ссылки на скачивание" % entry.get("title"))
        if log:
            log("Скачиваю %s…" % entry["filename"])
        try:
            core.download_file(entry["url"], dest, entry.get("size") or None,
                               entry.get("sha1") or None)
        except Exception as exc:  # noqa: BLE001
            try:
                dest.unlink()
            except OSError:
                pass
            raise CurseForgeError("Не удалось скачать %s: %s"
                                  % (entry["filename"], exc)) from exc
        installed.append(entry)
    return installed
