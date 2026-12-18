# -*- coding: utf-8 -*-
"""Ядро лаунчера: манифест версий, загрузка файлов, сборка аргументов и запуск.

Без сторонних зависимостей: только стандартная библиотека Python.
Ver 1.0 — оффлайн-аккаунт, ванильные версии.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

VERSION_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
RESOURCES_URL = "https://resources.download.minecraft.net"
FABRIC_META_URL = "https://meta.fabricmc.net/v2/versions"
QUILT_META_URL = "https://meta.quiltmc.org/v3"
FORGE_MAVEN_URL = "https://maven.minecraftforge.net/net/minecraftforge/forge"
NEOFORGE_MAVEN_URL = "https://maven.neoforged.net/releases/net/neoforged"
USER_AGENT = "MinimalLauncher/1.0"
DOWNLOAD_RETRIES = 5
RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}

LOADER_NAMES = {
    "vanilla": "Vanilla",
    "fabric": "Fabric",
    "quilt": "Quilt",
    "forge": "Forge",
    "neoforge": "NeoForge",
}


StatusCb = Callable[[str], None]
ProgressCb = Callable[[int, int, str], None]  # done_bytes, total_bytes, text
LogCb = Callable[[str], None]


class LauncherError(Exception):
    """Понятная пользователю ошибка."""


# --------------------------------------------------------------------------- #
#  Утилиты
# --------------------------------------------------------------------------- #
def _log_noop(_msg: str) -> None:
    pass


def _retryable_error(exc: Exception) -> bool:
    """Сетевые обрывы и временные ошибки сервера имеет смысл повторять."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in RETRYABLE_HTTP
    if isinstance(exc, (urllib.error.URLError, OSError, TimeoutError,
                        ConnectionError, http.client.HTTPException)):
        return True
    return False


def http_json(url: str) -> dict:
    last: Optional[Exception] = None
    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Connection": "close"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            if not _retryable_error(exc) or attempt == DOWNLOAD_RETRIES:
                break
            time.sleep(min(0.8 * attempt, 4.0))
    raise LauncherError("Не удалось загрузить данные с сервера: %s" % last)


def download_file(url: str, dest: Path, size: Optional[int] = None,
                  sha1: Optional[str] = None,
                  retries: int = DOWNLOAD_RETRIES) -> None:
    """Скачивает файл атомарно (через .part), проверяет размер/sha1 если заданы.

    Обрыв соединения (WinError 10054 и подобные), таймаут или неполная
    загрузка не считаются фатальными: файл докачивается с места обрыва
    (HTTP Range), всего до ``retries`` попыток. Это важно для больших
    jar-файлов и ассетов на нестабильных каналах.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    last: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        offset = tmp.stat().st_size if tmp.exists() else 0
        if size is not None and offset > size:
            try:
                tmp.unlink()
            except OSError:
                pass
            offset = 0
        if size is not None and offset == size and offset > 0:
            # Предыдущая попытка успела скачать всё, но не проверила файл.
            pass
        headers = {
            "User-Agent": USER_AGENT,
            "Accept-Encoding": "identity",
            "Connection": "close",
        }
        if offset:
            headers["Range"] = "bytes=%d-" % offset
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, \
                    open(tmp, "ab" if offset else "wb") as fh:
                status = getattr(resp, "status", 200)
                if offset and status != 206:
                    # Сервер не поддержал докачку — начинаем файл заново.
                    fh.seek(0)
                    fh.truncate()
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    fh.write(chunk)
            if size is not None and tmp.stat().st_size != size:
                if tmp.stat().st_size < size:
                    raise LauncherError(
                        "Файл скачан не полностью: %s (%d из %d байт)"
                        % (dest.name, tmp.stat().st_size, size))
                raise LauncherError(
                    "Размер файла не совпал: %s (ожидалось %d, получено %d)"
                    % (dest.name, size, tmp.stat().st_size))
            if sha1:
                h = hashlib.sha1()
                with open(tmp, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                if h.hexdigest() != sha1:
                    raise LauncherError(
                        "Контрольная сумма не совпала: %s" % dest.name)
            os.replace(str(tmp), str(dest))
            return
        except Exception as exc:  # noqa: BLE001
            last = exc
            if isinstance(exc, LauncherError) and "сумма" in str(exc):
                # Повреждённый .part нельзя докачивать — начинаем заново.
                try:
                    tmp.unlink()
                except OSError:
                    pass
            elif isinstance(exc, LauncherError) and "не полностью" not in str(exc):
                # Несовпадение размера (файл больше ожидаемого) — заново.
                try:
                    tmp.unlink()
                except OSError:
                    pass
            if not _retryable_error(exc) and not isinstance(exc, LauncherError):
                break
            if attempt == retries:
                break
            time.sleep(min(0.8 * attempt, 4.0))

    try:
        if tmp.exists():
            tmp.unlink()
    except OSError:
        pass
    hint = ""
    text = str(last or "")
    if isinstance(last, (urllib.error.URLError, OSError,
                         http.client.HTTPException)) or "10054" in text:
        hint = (" Соединение с сервером оборвалось. Проверьте интернет, "
                "VPN/прокси и антивирус, затем попробуйте снова.")
    raise LauncherError("Не удалось скачать %s:%s %s"
                        % (dest.name, hint, last or "неизвестная ошибка"))


def _file_ok(path: Path, size: Optional[int]) -> bool:
    try:
        if not path.is_file():
            return False
        return size is None or path.stat().st_size == size
    except OSError:
        return False


def _os_name() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "osx"
    return "linux"


def _os_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("amd64", "x86_64", "x64"):
        return "x64"
    if machine in ("x86", "i386", "i686", "i86pc"):
        return "x86"
    if "arm" in machine or "aarch" in machine:
        return "arm64"
    return machine


def _rule_matches(rule: dict, features: Dict[str, bool]) -> bool:
    os_rule = rule.get("os") or {}
    if "name" in os_rule and os_rule["name"] != _os_name():
        return False
    if "arch" in os_rule and os_rule["arch"] != _os_arch():
        return False
    if "version" in os_rule:
        try:
            if not re.search(os_rule["version"], platform.release()):
                return False
        except re.error:
            return False
    for key, value in (rule.get("features") or {}).items():
        if bool(features.get(key, False)) != bool(value):
            return False
    return True


def rules_allow(rules: Optional[List[dict]], features: Dict[str, bool]) -> bool:
    """Правила применяются по порядку, побеждает последнее совпавшее."""
    if not rules:
        return True
    allowed = False
    for rule in rules:
        if _rule_matches(rule, features):
            allowed = rule.get("action") == "allow"
    return allowed


def maven_path(name: str) -> str:
    """org.lwjgl:lwjgl:3.3.1:natives-windows -> путь внутри libraries/."""
    ext = "jar"
    parts = name.split(":")
    group, artifact, version = parts[0], parts[1], parts[2]
    classifier = parts[3] if len(parts) > 3 else ""
    if "@" in artifact:
        artifact, ext = artifact.split("@", 1)
    if "@" in version:
        version, ext = version.split("@", 1)
    filename = "%s-%s%s.%s" % (artifact, version,
                               ("-" + classifier) if classifier else "", ext)
    return "/".join(group.split(".") + [artifact, version, filename])


def library_key(name: str) -> Tuple[str, str, str]:
    """Ключ группы библиотеки: group, artifact, classifier (без версии)."""
    parts = name.split(":")
    if len(parts) < 2:
        return (name, "", "")
    group, artifact = parts[0], parts[1]
    classifier = parts[3] if len(parts) > 3 else ""
    return (group, artifact, classifier)


def version_key(value: str) -> Tuple[int, ...]:
    """Числовой ключ сортировки версий: 1.21.1-47.4.0 -> (1,21,1,47,4,0)."""
    return tuple(int(part) for part in re.findall(r"\d+", str(value)))


def offline_uuid(username: str) -> str:
    digest = hashlib.md5(("OfflinePlayer:" + username).encode("utf-8")).digest()
    return digest.hex()


def _extract_natives(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(archive)) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/") or name.startswith("META-INF/"):
                continue
            target = dest / name
            try:
                target.resolve().relative_to(dest.resolve())
            except ValueError:
                continue  # защита от zip-slip
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                out.write(src.read())


# --------------------------------------------------------------------------- #
#  Поиск Java
# --------------------------------------------------------------------------- #
def _java_major(java_path: str) -> Optional[int]:
    try:
        proc = subprocess.run(
            [java_path, "-version"], capture_output=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
    match = re.search(r'version "([\d._]+)"', text)
    if not match:
        return None
    parts = match.group(1).replace("_", ".").split(".")
    try:
        if parts[0] == "1" and len(parts) > 1:
            return int(parts[1])
        return int(parts[0])
    except (ValueError, IndexError):
        return None


def find_java_installations() -> List[Tuple[str, Optional[int]]]:
    """Возвращает список (путь_к_java.exe, major_version), без дубликатов."""
    from shutil import which

    candidates: List[str] = []
    env_home = os.environ.get("JAVA_HOME")
    if env_home:
        candidates.append(os.path.join(env_home, "bin", "java.exe"))
    found = which("java")
    if found:
        candidates.append(found)

    patterns = [
        r"C:\Program Files\Java\*\bin\java.exe",
        r"C:\Program Files\Eclipse Adoptium\*\bin\java.exe",
        r"C:\Program Files\Eclipse Foundation\*\bin\java.exe",
        r"C:\Program Files\Microsoft\jdk-*\bin\java.exe",
        r"C:\Program Files\Zulu\*\bin\java.exe",
        r"C:\Program Files\BellSoft\*\bin\java.exe",
        r"C:\Program Files\Amazon Corretto\*\bin\java.exe",
        r"C:\Program Files (x86)\Java\*\bin\java.exe",
        r"%LOCALAPPDATA%\Programs\Eclipse Adoptium\*\bin\java.exe",
        r"%APPDATA%\.minecraft\runtime\*\*\*\bin\java.exe",
        r"%APPDATA%\*\java\*\bin\java.exe",
        r"%APPDATA%\*\tools\java*\bin\java.exe",
        r"%LOCALAPPDATA%\Programs\*\runtime\*\bin\java.exe",
    ]
    base = Path(os.path.expandvars(r"%APPDATA%")) / ".minecraft" / "runtime"
    if base.is_dir():
        patterns.append(str(base / "*" / "*" / "*" / "bin" / "java.exe"))
    from glob import glob

    for pattern in patterns:
        for path in glob(os.path.expandvars(pattern)):
            candidates.append(path)

    result: List[Tuple[str, Optional[int]]] = []
    seen = set()
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        result.append((path, _java_major(path)))
    result.sort(key=lambda item: (item[1] or 0,
                                  0 if "javapath" in item[0].lower() else 1),
                reverse=True)
    return result


# --------------------------------------------------------------------------- #
#  Лаунчер
# --------------------------------------------------------------------------- #
class MinecraftLauncher:
    def __init__(self, root: Path, status: StatusCb = _log_noop,
                 progress: ProgressCb = lambda d, t, s: None,
                 log: LogCb = _log_noop,
                 game_dir: Optional[Path] = None) -> None:
        self.root = Path(root)
        self.game_dir = Path(game_dir) if game_dir else self.root
        self.status = status
        self.progress = progress
        self.log = log
        self.launcher_dir = self.root / "launcher"
        self.launcher_dir.mkdir(parents=True, exist_ok=True)

        self.manifest: Optional[dict] = None
        self.version_json: Optional[dict] = None
        self.version_id: Optional[str] = None
        self.classpath: List[Path] = []
        self.natives_dir = self.root / "versions" / "_natives"

    # -- манифест / версии ---------------------------------------------------
    def load_manifest(self, refresh: bool = False) -> dict:
        cache = self.launcher_dir / "version_manifest_v2.json"
        if not refresh and cache.is_file():
            try:
                self.manifest = json.loads(cache.read_text("utf-8"))
                return self.manifest
            except (OSError, ValueError):
                pass
        self.status("Получаю список версий Minecraft…")
        try:
            manifest = http_json(VERSION_MANIFEST_URL)
        except Exception as exc:  # noqa: BLE001 - показываем причину пользователю
            if cache.is_file():
                self.log("Не удалось обновить список версий, использую кэш: %s" % exc)
                self.manifest = json.loads(cache.read_text("utf-8"))
                return self.manifest
            raise LauncherError("Нет доступа к серверам Mojang: %s" % exc)
        cache.write_text(json.dumps(manifest), "utf-8")
        self.manifest = manifest
        return manifest

    def fetch_versions(self, include_snapshots: bool = False) -> List[dict]:
        manifest = self.load_manifest()
        wanted = {"release"}
        if include_snapshots:
            wanted.add("snapshot")
        return [v for v in manifest.get("versions", []) if v.get("type") in wanted]

    def _version_entry(self, version_id: str) -> dict:
        if self.manifest is None:
            self.load_manifest()
        for item in self.manifest.get("versions", []):
            if item.get("id") == version_id:
                return item
        raise LauncherError("Версия %s не найдена в манифесте" % version_id)

    def load_version(self, version_id: str) -> dict:
        data = self._resolve(version_id)
        self.version_json = data
        self.version_id = version_id
        return data

    def _read_version_json(self, version_id: str) -> dict:
        path = self.root / "versions" / version_id / (version_id + ".json")
        if not _file_ok(path, None):
            entry = self._version_entry(version_id)
            self.status("Скачиваю описание версии %s…" % version_id)
            download_file(entry["url"], path)
        return json.loads(path.read_text("utf-8"))

    def _resolve(self, version_id: str, depth: int = 0) -> dict:
        """Раскрывает inheritsFrom (Fabric/Forge и т.п.) в один профиль."""
        if depth > 5:
            raise LauncherError("Слишком глубокая цепочка наследования версий")
        data = self._read_version_json(version_id)
        parent_id = data.get("inheritsFrom")
        if not parent_id:
            resolved = dict(data)
            resolved["_base_id"] = version_id
            return resolved

        parent = self._resolve(parent_id, depth + 1)
        merged = dict(parent)
        for key, value in data.items():
            if key in ("libraries", "arguments", "inheritsFrom"):
                continue
            if isinstance(value, (dict, list)) and not value:
                continue
            merged[key] = value

        # дочерние библиотеки отменяют одноимённые родительские (без версии)
        parent_libs = list(parent.get("libraries") or [])
        child_libs = [lib for lib in (data.get("libraries") or [])
                      if isinstance(lib, dict)]
        child_keys = {library_key(lib["name"]) for lib in child_libs
                      if lib.get("name")}
        if child_keys:
            parent_libs = [lib for lib in parent_libs
                           if not (isinstance(lib, dict) and lib.get("name")
                                   and library_key(lib["name"]) in child_keys)]
        merged["libraries"] = parent_libs + child_libs
        p_args = parent.get("arguments") or {}
        c_args = data.get("arguments") or {}
        merged["arguments"] = {
            "game": list(p_args.get("game") or []) + list(c_args.get("game") or []),
            "jvm": list(p_args.get("jvm") or []) + list(c_args.get("jvm") or []),
        }
        merged["_base_id"] = parent.get("_base_id") or parent_id
        return merged

    # -- Fabric --------------------------------------------------------------
    def fabric_loaders(self, refresh: bool = False) -> List[dict]:
        return self._fabric_cached("loader", "fabric_loaders.json", refresh)

    def fabric_game_versions(self, refresh: bool = False) -> List[dict]:
        return self._fabric_cached("game", "fabric_games.json", refresh)

    def _fabric_cached(self, endpoint: str, cache_name: str,
                       refresh: bool) -> List[dict]:
        cache = self.launcher_dir / cache_name
        if not refresh and cache.is_file():
            try:
                return json.loads(cache.read_text("utf-8"))
            except (OSError, ValueError):
                pass
        try:
            data = http_json("%s/%s" % (FABRIC_META_URL, endpoint))
        except Exception as exc:  # noqa: BLE001
            if cache.is_file():
                return json.loads(cache.read_text("utf-8"))
            raise LauncherError("Fabric Meta недоступен: %s" % exc)
        try:
            cache.write_text(json.dumps(data), "utf-8")
        except OSError:
            pass
        return data

    def latest_fabric_loader(self) -> str:
        loaders = self.fabric_loaders()
        for item in loaders:
            if item.get("stable"):
                return item["version"]
        if not loaders:
            raise LauncherError("Fabric: список загрузчиков пуст")
        return loaders[0]["version"]

    def install_fabric(self, game_version: str, loader_version: str) -> str:
        """Скачивает профиль Fabric и возвращает его version_id."""
        profile_id = "fabric-loader-%s-%s" % (loader_version, game_version)
        path = self.root / "versions" / profile_id / (profile_id + ".json")
        if _file_ok(path, None):
            return profile_id
        url = "%s/loader/%s/%s/profile/json" % (FABRIC_META_URL, game_version,
                                                loader_version)
        self.status("Загружаю профиль Fabric %s…" % loader_version)
        try:
            data = http_json(url)
        except Exception as exc:  # noqa: BLE001
            raise LauncherError(
                "Не удалось получить профиль Fabric %s для %s: %s"
                % (loader_version, game_version, exc))
        profile_id = data.get("id") or profile_id
        path = self.root / "versions" / profile_id / (profile_id + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), "utf-8")
        self.log("Fabric: профиль %s" % profile_id)
        return profile_id

    # -- Quilt / Forge / NeoForge -------------------------------------------
    def _cached_json(self, url: str, cache_name: str,
                     refresh: bool = False):
        cache = self.launcher_dir / cache_name
        if not refresh and cache.is_file():
            try:
                return json.loads(cache.read_text("utf-8"))
            except (OSError, ValueError):
                pass
        try:
            data = http_json(url)
        except Exception as exc:  # noqa: BLE001
            if cache.is_file():
                try:
                    return json.loads(cache.read_text("utf-8"))
                except (OSError, ValueError):
                    pass
            raise LauncherError("Не удалось получить данные загрузчика: %s"
                                % exc)
        try:
            cache.write_text(json.dumps(data), "utf-8")
        except OSError:
            pass
        return data

    def quilt_game_versions(self, refresh: bool = False) -> List[dict]:
        return self._cached_json(QUILT_META_URL + "/versions/game",
                                 "quilt_games.json", refresh)

    def quilt_loaders(self, game_version: str,
                      refresh: bool = False) -> List[dict]:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", game_version)
        return self._cached_json(
            "%s/versions/loader/%s" % (QUILT_META_URL,
                                       urllib.parse.quote(game_version)),
            "quilt_loaders_%s.json" % safe, refresh)

    def _maven_versions(self, url: str, cache_name: str,
                        refresh: bool = False) -> List[str]:
        cache = self.launcher_dir / cache_name
        if not refresh and cache.is_file():
            try:
                data = json.loads(cache.read_text("utf-8"))
                if isinstance(data, list):
                    return [str(item) for item in data]
            except (OSError, ValueError):
                pass
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=60) as response:
                root = ET.fromstring(response.read())
            versions = [node.text.strip() for node in root.findall(".//version")
                        if node.text and node.text.strip()]
        except Exception as exc:  # noqa: BLE001
            if cache.is_file():
                try:
                    return [str(item) for item in
                            json.loads(cache.read_text("utf-8"))]
                except (OSError, ValueError):
                    pass
            raise LauncherError("Не удалось получить список версий: %s" % exc)
        try:
            cache.write_text(json.dumps(versions), "utf-8")
        except OSError:
            pass
        return versions

    def forge_versions(self, refresh: bool = False) -> List[str]:
        return self._maven_versions(
            FORGE_MAVEN_URL + "/maven-metadata.xml",
            "forge_versions.json", refresh)

    def neoforge_versions(self, refresh: bool = False) -> List[str]:
        return self._maven_versions(
            NEOFORGE_MAVEN_URL + "/neoforge/maven-metadata.xml",
            "neoforge_versions.json", refresh)

    def neoforge_legacy_versions(self, refresh: bool = False) -> List[str]:
        return self._maven_versions(
            NEOFORGE_MAVEN_URL + "/forge/maven-metadata.xml",
            "neoforge_legacy_versions.json", refresh)

    @staticmethod
    def _neoforge_candidates(version: str) -> List[str]:
        """Возможные версии игры для артефакта NeoForge (от точной к общей)."""
        if "-" in version and version.startswith("1."):
            return [version.split("-", 1)[0]]
        parts = version.split(".")
        if len(parts) < 2 or not parts[0].isdigit():
            return []
        first = int(parts[0])
        if 20 <= first <= 25:
            second = parts[1]
            if second == "0":
                return ["1.%d" % first]
            return ["1.%d.%s" % (first, second)]
        if first >= 26:
            # 26.3.0.112 -> ["26.3.0", "26.3"]; последняя часть — сборка.
            return [".".join(parts[:index])
                    for index in range(len(parts) - 1, 1, -1)]
        return []

    @classmethod
    def _neoforge_game(cls, version: str, known=None) -> str:
        """21.1.268 -> 1.21.1; 20.4.237 -> 1.20.4; 1.20.1-47.1.106 -> 1.20.1."""
        candidates = cls._neoforge_candidates(version)
        if known:
            for candidate in candidates:
                if candidate in known:
                    return candidate
        return candidates[-1] if candidates else ""

    @staticmethod
    def _manifest_order(games: List[str]) -> List[str]:
        seen, result = set(), []
        for game in games:
            if game and game not in seen:
                seen.add(game)
                result.append(game)
        return result

    def forge_game_versions(self, snapshots: bool = False,
                            refresh: bool = False) -> List[str]:
        supported = {value.split("-", 1)[0]
                     for value in self.forge_versions(refresh) if "-" in value}
        ordered = [item["id"] for item in self.fetch_versions(snapshots)
                   if item.get("id") in supported]
        rest = sorted(supported - set(ordered), key=version_key, reverse=True)
        return self._manifest_order(ordered + rest)

    def neoforge_game_versions(self, snapshots: bool = False,
                               refresh: bool = False) -> List[str]:
        manifest = [item["id"] for item in self.fetch_versions(snapshots)]
        known = set(manifest)
        supported = set()
        for value in self.neoforge_versions(refresh):
            game = self._neoforge_game(value, known)
            if game:
                supported.add(game)
        for value in self.neoforge_legacy_versions(refresh):
            if "-" in value:
                supported.add(value.split("-", 1)[0])
        ordered = [game for game in manifest if game in supported]
        rest = sorted(supported - set(ordered), key=version_key, reverse=True)
        return self._manifest_order(ordered + rest)

    def loader_game_versions(self, loader: str, snapshots: bool = False,
                             refresh: bool = False) -> List[str]:
        """Версии игры, поддерживаемые выбранным загрузчиком."""
        loader = (loader or "vanilla").lower()
        if loader == "fabric":
            return [item["version"] for item in self.fabric_game_versions(refresh)
                    if item.get("stable") or snapshots]
        if loader == "quilt":
            return [item["version"] for item in self.quilt_game_versions(refresh)
                    if item.get("stable") or snapshots]
        if loader == "forge":
            return self.forge_game_versions(snapshots, refresh)
        if loader == "neoforge":
            return self.neoforge_game_versions(snapshots, refresh)
        return [item["id"] for item in self.fetch_versions(snapshots)]

    def loader_versions(self, loader: str, game_version: str,
                        refresh: bool = False) -> List[str]:
        loader = (loader or "vanilla").lower()
        if loader == "fabric":
            items = self.fabric_loaders(refresh)
            stable = [item["version"] for item in items
                      if item.get("stable") and item.get("version")]
            values = stable or [item["version"] for item in items
                                if item.get("version")]
            return sorted(set(values), key=version_key, reverse=True)
        if loader == "quilt":
            items = self.quilt_loaders(game_version, refresh)
            values = [(item.get("loader") or {}).get("version") or ""
                      for item in items]
            values = [value for value in values if value]
            stable = [value for value in values
                      if not re.search(r"-(beta|rc|pre|alpha)", value,
                                       re.IGNORECASE)]
            return sorted(set(stable or values), key=version_key,
                          reverse=True)
        if loader == "forge":
            prefix = game_version + "-"
            values = [value for value in self.forge_versions(refresh)
                      if value.startswith(prefix)]
            return sorted(set(values), key=version_key, reverse=True)
        if loader == "neoforge":
            known = {item["id"] for item in self.fetch_versions(True)}
            values = [value for value in self.neoforge_versions(refresh)
                      if self._neoforge_game(value, known) == game_version]
            values += [value for value in self.neoforge_legacy_versions(refresh)
                       if value.startswith(game_version + "-")]
            return sorted(set(values), key=version_key, reverse=True)
        return []

    def latest_loader(self, loader: str, game_version: str) -> str:
        values = self.loader_versions(loader, game_version)
        if not values:
            raise LauncherError(
                "%s не поддерживает Minecraft %s"
                % (LOADER_NAMES.get(loader, loader), game_version))
        return values[0]

    def install_quilt(self, game_version: str, loader_version: str) -> str:
        profile_id = "quilt-loader-%s-%s" % (loader_version, game_version)
        path = self.root / "versions" / profile_id / (profile_id + ".json")
        if _file_ok(path, None):
            return profile_id
        url = "%s/versions/loader/%s/%s/profile/json" % (
            QUILT_META_URL, urllib.parse.quote(game_version),
            urllib.parse.quote(loader_version))
        self.status("Загружаю профиль Quilt %s…" % loader_version)
        try:
            data = http_json(url)
        except Exception as exc:  # noqa: BLE001
            raise LauncherError(
                "Не удалось получить профиль Quilt %s для %s: %s"
                % (loader_version, game_version, exc))
        profile_id = data.get("id") or profile_id
        path = self.root / "versions" / profile_id / (profile_id + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), "utf-8")
        self.log("Quilt: профиль %s" % profile_id)
        return profile_id

    @staticmethod
    def _forge_installer(loader: str, game_version: str,
                         version: str) -> Tuple[str, str, str]:
        """Возвращает (ссылка, имя файла, ожидаемый id профиля)."""
        if loader == "forge":
            artifact = version if version.startswith(game_version + "-") \
                else "%s-%s" % (game_version, version)
            suffix = artifact[len(game_version) + 1:] \
                if artifact.startswith(game_version + "-") else artifact
            url = "%s/%s/forge-%s-installer.jar" % (
                FORGE_MAVEN_URL, artifact, artifact)
            return url, "forge-%s-installer.jar" % artifact, \
                "%s-forge-%s" % (game_version, suffix)
        artifact = version
        if artifact.startswith(game_version + "-"):
            suffix = artifact[len(game_version) + 1:]
            name = "forge-%s-installer.jar" % artifact
            url = "%s/forge/%s/%s" % (NEOFORGE_MAVEN_URL, artifact, name)
            return url, name, "%s-forge-%s" % (game_version, suffix)
        name = "neoforge-%s-installer.jar" % artifact
        url = "%s/neoforge/%s/%s" % (NEOFORGE_MAVEN_URL, artifact, name)
        return url, name, "neoforge-%s" % artifact

    @staticmethod
    def _installer_profile_id(installer: Path, fallback: str) -> str:
        try:
            with zipfile.ZipFile(str(installer)) as archive:
                data = json.loads(archive.read("install_profile.json")
                                  .decode("utf-8"))
            for value in (data.get("version"),
                          (data.get("install") or {}).get("version")):
                if value:
                    return str(value)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass
        return fallback

    def _ensure_launcher_profiles(self) -> None:
        path = self.root / "launcher_profiles.json"
        if path.is_file():
            return
        try:
            path.write_text(json.dumps({
                "profiles": {}, "settings": {}, "version": 3,
            }, ensure_ascii=False), "utf-8")
        except OSError:
            pass

    def install_forge(self, loader: str, game_version: str, version: str,
                      java_path: str) -> str:
        url, filename, fallback = self._forge_installer(
            loader, game_version, version)
        # Современные установщики используют предсказуемый id профиля.
        path = self.root / "versions" / fallback / (fallback + ".json")
        if _file_ok(path, None):
            return fallback
        installer = self.launcher_dir / "installers" / filename
        if not _file_ok(installer, None):
            self.status("Скачиваю установщик %s…"
                        % LOADER_NAMES.get(loader, loader))
            try:
                download_file(url, installer)
            except Exception as exc:  # noqa: BLE001
                raise LauncherError(
                    "Не удалось скачать установщик %s: %s"
                    % (LOADER_NAMES.get(loader, loader), exc))
        profile_id = self._installer_profile_id(installer, fallback)
        path = self.root / "versions" / profile_id / (profile_id + ".json")
        if _file_ok(path, None):
            return profile_id
        if not os.path.isfile(java_path):
            raise LauncherError(
                "Для установки %s нужна Java. Выберите java.exe в настройках."
                % LOADER_NAMES.get(loader, loader))
        self._ensure_launcher_profiles()
        self.status("Устанавливаю %s %s — это может занять несколько минут…"
                    % (LOADER_NAMES.get(loader, loader), version))
        self.log("Установщик %s: %s" % (LOADER_NAMES.get(loader, loader),
                                         installer.name))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [java_path, "-jar", str(installer), "--installClient",
                 str(self.root)],
                cwd=str(self.root), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise LauncherError("Не удалось запустить установщик: %s" % exc)
        tail = []
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            tail.append(line)
            if len(tail) > 20:
                tail.pop(0)
            self.log(line)
        code = proc.wait()
        if code != 0:
            raise LauncherError(
                "Установщик %s завершился с кодом %s.\n%s"
                % (LOADER_NAMES.get(loader, loader), code,
                   "\n".join(tail[-8:])))
        if not _file_ok(path, None):
            # Установщик мог создать профиль с другим id — ищем свежий.
            best = None
            versions_dir = self.root / "versions"
            try:
                for folder in versions_dir.iterdir():
                    if not folder.is_dir():
                        continue
                    candidate = folder / (folder.name + ".json")
                    if not candidate.is_file():
                        continue
                    try:
                        data = json.loads(candidate.read_text("utf-8"))
                    except (OSError, ValueError):
                        continue
                    if data.get("inheritsFrom") == game_version:
                        if best is None or candidate.stat().st_mtime > best[0]:
                            best = (candidate.stat().st_mtime, folder.name)
            except OSError:
                pass
            if best is None:
                raise LauncherError(
                    "%s установился, но профиль версии не найден."
                    % LOADER_NAMES.get(loader, loader))
            profile_id = best[1]
        self.log("%s установлен: %s" % (LOADER_NAMES.get(loader, loader),
                                         profile_id))
        return profile_id

    def install_loader(self, loader: str, game_version: str, version: str,
                       java_path: str) -> str:
        loader = (loader or "vanilla").lower()
        if loader in ("", "vanilla"):
            return game_version
        if not version:
            version = self.latest_loader(loader, game_version)
        if loader == "fabric":
            return self.install_fabric(game_version, version)
        if loader == "quilt":
            return self.install_quilt(game_version, version)
        if loader in ("forge", "neoforge"):
            return self.install_forge(loader, game_version, version, java_path)
        raise LauncherError("Неизвестный загрузчик: %s" % loader)

    # -- план загрузки -------------------------------------------------------
    def _library_files(self, features: Dict[str, bool]) -> Tuple[List[Path], List[Tuple[dict, Path]]]:
        """Возвращает (classpath, natives) и попутно наполняет список скачивания."""
        cp: List[Path] = []
        natives: List[Tuple[dict, Path]] = []
        assert self.version_json is not None
        lib_root = self.root / "libraries"
        arch_bits = "64" if sys.maxsize > 2 ** 32 else "32"

        for lib in self.version_json.get("libraries", []):
            if not rules_allow(lib.get("rules"), features):
                continue
            downloads = lib.get("downloads") or {}
            artifact = downloads.get("artifact")
            if artifact:
                path = lib_root / artifact["path"]
                self._pending.append({
                    "url": artifact["url"], "path": path,
                    "size": artifact.get("size"), "sha1": artifact.get("sha1"),
                })
                cp.append(path)
            elif lib.get("name") and lib.get("url"):
                # maven-библиотека без downloads (например, Fabric)
                rel = maven_path(lib["name"])
                path = lib_root / rel
                self._pending.append({
                    "url": lib["url"].rstrip("/") + "/" + rel,
                    "path": path, "size": lib.get("size"),
                    "sha1": lib.get("sha1"),
                })
                cp.append(path)

            natives_map = lib.get("natives") or {}
            classifier = natives_map.get("windows")
            if classifier:
                classifier = classifier.replace("${arch}", arch_bits)
                info = (downloads.get("classifiers") or {}).get(classifier)
                if info:
                    path = lib_root / info["path"]
                    self._pending.append({
                        "url": info["url"], "path": path,
                        "size": info.get("size"), "sha1": info.get("sha1"),
                    })
                    natives.append((lib, path))
        return cp, natives

    def _asset_index(self, features: Dict[str, bool]) -> Tuple[str, List[dict], Optional[dict]]:
        assert self.version_json is not None
        index_info = self.version_json.get("assetIndex")
        if not index_info:
            return "legacy", [], None
        index_id = index_info["id"]
        index_path = self.root / "assets" / "indexes" / (index_id + ".json")
        if not _file_ok(index_path, index_info.get("size")):
            self._pending.append({
                "url": index_info["url"], "path": index_path,
                "size": index_info.get("size"), "sha1": index_info.get("sha1"),
            })
        # сами объекты добавим после скачивания индекса
        return index_id, [], index_info

    def prepare(self, version_id: str, username: str, memory_mb: int,
                java_path: str, dry_run: bool = False,
                account: Optional[dict] = None,
                jvm_extra: Optional[List[str]] = None) -> dict:
        """Готовит файлы и возвращает {'cmd': [...], 'files': N, 'bytes': N}."""
        self.log("Версия: %s, ник: %s" % (version_id, username))
        data = self.load_version(version_id)
        self.status("Планирую загрузку…")

        required = (data.get("javaVersion") or {}).get("majorVersion")
        if required:
            actual = _java_major(java_path)
            if actual and actual != required:
                self.log("Внимание: версия %s рассчитана на Java %d, а выбрана Java %d"
                         % (version_id, required, actual))

        features = {
            "is_demo_user": False,
            "has_custom_resolution": False,
            "has_quick_plays_support": False,
            "is_quick_play_singleplayer": False,
            "is_quick_play_multiplayer": False,
            "is_quick_play_realms": False,
        }
        pending: List[dict] = []
        self._pending = pending

        # клиент (для Fabric jar берём у базовой ванильной версии)
        client = (data.get("downloads") or {}).get("client")
        base_id = data.get("_base_id") or version_id
        vdir = self.root / "versions" / version_id
        client_jar = self.root / "versions" / base_id / (base_id + ".jar")
        if client:
            if not _file_ok(client_jar, client.get("size")):
                pending.append({
                    "url": client["url"], "path": client_jar,
                    "size": client.get("size"), "sha1": client.get("sha1"),
                })
        else:
            raise LauncherError("В описании версии нет клиентского jar")

        # библиотеки + сам клиент в конец classpath
        classpath, natives = self._library_files(features)
        classpath.append(client_jar)
        self.classpath = classpath
        self.natives_dir = vdir / ("natives-" + version_id)

        # индекс ассетов + лог-конфиг
        index_id, _objects, index_info = self._asset_index(features)
        log_arg = None
        logging_cfg = (data.get("logging") or {}).get("client")
        if logging_cfg:
            log_file = logging_cfg.get("file") or {}
            if log_file.get("url"):
                log_path = self.root / "assets" / "log_configs" / log_file["id"]
                if not _file_ok(log_path, log_file.get("size")):
                    pending.append({
                        "url": log_file["url"], "path": log_path,
                        "size": log_file.get("size"), "sha1": log_file.get("sha1"),
                    })
                log_arg = (logging_cfg.get("argument") or "").replace(
                    "${path}", str(log_path))

        files_new = [p for p in pending if not _file_ok(p["path"], p.get("size"))]
        total_bytes = sum(int(p.get("size") or 0) for p in files_new)

        if dry_run:
            return {"cmd": [], "files": len(files_new), "bytes": total_bytes,
                    "index": index_id, "log_arg": log_arg, "natives": len(natives)}

        if files_new:
            self.status("Скачиваю файлы: %d шт., %.1f МБ" %
                        (len(files_new), total_bytes / 1048576.0))
            self._download_many(files_new)

        # ассеты (после того как индекс на диске)
        if index_info:
            index_path = self.root / "assets" / "indexes" / (index_id + ".json")
            index = json.loads(index_path.read_text("utf-8"))
            asset_files = []
            for name, obj in index.get("objects", {}).items():
                h = obj["hash"]
                size = int(obj.get("size") or 0)
                dest = self.root / "assets" / "objects" / h[:2] / h
                if not _file_ok(dest, size):
                    asset_files.append({
                        "url": "%s/%s/%s" % (RESOURCES_URL, h[:2], h),
                        "path": dest, "size": size, "sha1": h,
                    })
            if asset_files:
                total = sum(int(a["size"]) for a in asset_files)
                self.status("Скачиваю ресурсы: %d файлов, %.1f МБ" %
                            (len(asset_files), total / 1048576.0))
                self._download_many(asset_files)
            self._materialize_legacy_assets(index, index_id)

        # распаковка нативов
        if natives:
            self.status("Распаковываю нативные библиотеки…")
            self.natives_dir.mkdir(parents=True, exist_ok=True)
            for _lib, archive in natives:
                try:
                    _extract_natives(archive, self.natives_dir)
                except (zipfile.BadZipFile, OSError) as exc:
                    raise LauncherError("Не удалось распаковать %s: %s" % (archive.name, exc))

        self.status("Собираю команду запуска…")
        cmd = self._build_command(username, memory_mb, java_path, index_id,
                                  log_arg, account, jvm_extra)
        return {"cmd": cmd, "files": len(files_new), "bytes": total_bytes,
                "index": index_id, "natives": len(natives)}

    def _materialize_legacy_assets(self, index: dict, index_id: str) -> None:
        """Для версий до 1.7: раскладка объектов в assets/virtual или resources."""
        virtual = index.get("virtual")
        map_to = index.get("map_to_resources")
        if not virtual and not map_to:
            return
        objects = index.get("objects", {})
        if map_to:
            target_root = self.root / "resources"
        else:
            target_root = self.root / "assets" / "virtual" / (virtual or "legacy")
        import shutil
        for name, obj in objects.items():
            src = self.root / "assets" / "objects" / obj["hash"][:2] / obj["hash"]
            dest = target_root / name
            if dest.is_file():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(str(src), str(dest))
            except OSError:
                pass

    # -- загрузка ------------------------------------------------------------
    def _download_many(self, files: List[dict]) -> None:
        total = sum(int(f.get("size") or 0) for f in files)
        lock = threading.Lock()
        state = {"done": 0, "count": 0}
        count = len(files)

        def work(item: dict) -> None:
            try:
                download_file(item["url"], item["path"],
                              item.get("size"), item.get("sha1"))
            except Exception as exc:  # noqa: BLE001
                raise LauncherError("Не скачался %s: %s" % (item["path"].name, exc))
            with lock:
                state["done"] += int(item.get("size") or 0)
                state["count"] += 1
                self.progress(state["done"], total,
                              "Файлы: %d/%d" % (state["count"], count))

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(work, files))
        self.progress(total, total, "Загрузка завершена")

    def required_java(self, version_id: str) -> Optional[int]:
        """Какую major-версию Java требует версия (нет данных — None)."""
        data = self.load_version(version_id)
        return (data.get("javaVersion") or {}).get("majorVersion")

    # -- команда -------------------------------------------------------------
    def _build_command(self, username: str, memory_mb: int, java_path: str,
                       index_id: str, log_arg: Optional[str],
                       account: Optional[dict] = None,
                       jvm_extra: Optional[List[str]] = None) -> List[str]:
        assert self.version_json is not None
        data = self.version_json
        vdir = self.root / "versions" / self.version_id
        sep = ";" if _os_name() == "windows" else ":"
        cp_str = sep.join(str(p) for p in self.classpath)

        # Аккаунт Ely.by или Microsoft: настоящие uuid/токен; для Ely.by
        # authlib-injector дополнительно подменяет сессии.
        player = account.get("name") if account else username
        player_uuid = account.get("uuid") if account else offline_uuid(username)
        access_token = account.get("access_token") if account else "0"
        user_type = (str(account.get("user_type") or "mojang")
                     if account else "legacy")
        auth_xuid = str(account.get("xuid") or "") if account else ""
        client_id = str(account.get("clientid") or "") if account else ""

        subs = {
            "auth_player_name": player,
            "version_name": self.version_id,
            "game_directory": str(self.game_dir),
            "assets_root": str(self.root / "assets"),
            "assets_index_name": index_id,
            "game_assets": str(self.root / "assets" / "virtual" / (index_id or "legacy")),
            "auth_uuid": player_uuid,
            "auth_access_token": access_token,
            "auth_session": "token:%s:%s" % (access_token, player_uuid),
            "user_type": user_type,
            "version_type": data.get("type", "release"),
            "auth_xuid": auth_xuid,
            "clientid": client_id,
            "natives_directory": str(self.natives_dir),
            "launcher_name": "minimal-launcher",
            "launcher_version": "1.0",
            "classpath": cp_str,
            "classpath_separator": sep,
            "library_directory": str(self.root / "libraries"),
            "resolution_width": "854",
            "resolution_height": "480",
            "user_properties": "{}",
        }

        def fill(value: str) -> str:
            for key, val in subs.items():
                value = value.replace("${%s}" % key, val)
            return value

        def collect(entries) -> List[str]:
            out: List[str] = []
            for entry in entries or []:
                if isinstance(entry, str):
                    out.append(entry)
                elif isinstance(entry, dict):
                    if rules_allow(entry.get("rules"), {}):
                        value = entry.get("value")
                        if isinstance(value, str):
                            out.append(value)
                        elif value:
                            out.extend(value)
            return out

        if "arguments" in data:
            jvm_args = collect(data["arguments"].get("jvm"))
            game_args = collect(data["arguments"].get("game"))
        else:
            jvm_args = ["-Djava.library.path=${natives_directory}", "-cp", "${classpath}"]
            game_args = (data.get("minecraftArguments") or "").split()

        if log_arg:
            position = 1 if jvm_args else 0
            jvm_args.insert(position, log_arg)

        memory = max(512, int(memory_mb))
        cmd = [java_path,
               "-Xms%dM" % min(memory, 1024),
               "-Xmx%dM" % memory,
               "-Dminecraft.launcher.brand=minimal-launcher",
               "-Dminecraft.launcher.version=1.0"]
        cmd += list(jvm_extra or [])
        cmd += [fill(a) for a in jvm_args]
        cmd.append(data["mainClass"])
        cmd += [fill(a) for a in game_args]
        return cmd

    # -- запуск --------------------------------------------------------------
    @staticmethod
    def _masked_command(cmd: List[str]) -> List[str]:
        """Скрывает accessToken в логе, чтобы сессия не утекала на экран."""
        out: List[str] = []
        hide_next = False
        for item in cmd:
            if hide_next:
                out.append("***")
                hide_next = False
            elif item in ("--accessToken", "--session"):
                out.append(item)
                hide_next = True
            elif item.startswith("--accessToken="):
                out.append("--accessToken=***")
            else:
                out.append(item)
        return out

    def run(self, version_id: str, username: str, memory_mb: int,
            java_path: str, account: Optional[dict] = None,
            jvm_extra: Optional[List[str]] = None) -> subprocess.Popen:
        info = self.prepare(version_id, username, memory_mb, java_path,
                            account=account, jvm_extra=jvm_extra)
        self.status("Запускаю игру…")
        self.log("Команда: " + " ".join(self._masked_command(info["cmd"])))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.game_dir.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.Popen(
                info["cmd"], cwd=str(self.game_dir),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=creationflags,
            )
        except OSError as exc:
            raise LauncherError("Не удалось запустить Java: %s" % exc)

        def pump() -> None:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    self.log(line)

        threading.Thread(target=pump, daemon=True).start()
        self.status("Игра запущена")
        return proc
