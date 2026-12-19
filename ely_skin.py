# -*- coding: utf-8 -*-
"""Скины Ely.by: текстуры, 3D-превью средствами Pillow и смена скина.

Просмотр скина работает без входа: текстуры берутся из открытого сервиса
Ely.by Skin System (skinsystem.ely.by) или из профиля аккаунта.

Смена скина выполняется через сайт ely.by: лаунчер получает сессию сайта
через OAuth2 account.ely.by (логин и пароль вводятся один раз в диалоге и
никуда не сохраняются), загружает PNG и надевает скин. Если автоматика
не сработала, пользователь может сменить скин на сайте и нажать «Обновить».
"""
from __future__ import annotations

import http.cookiejar
import io
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

SKINSYSTEM = "https://skinsystem.ely.by"
ACCOUNTS = "https://account.ely.by"
SITE = "https://ely.by"
AUTHSERVER = "https://authserver.ely.by"
MOJANG_SESSION = "https://sessionserver.mojang.com"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0 Safari/537.36")
LAUNCHER_UA = "MC-Launcher/1.0 (Ely.by skin preview)"

SKIN_MAX_BYTES = 196608  # ограничение сайта Ely.by — 192 КБ
SKIN_PAGE = SITE + "/skins/add"
SKIN_REFRESH_PAGE = SITE + "/account"


class SkinError(Exception):
    """Ошибка скина/сайта Ely.by с человекочитаемым текстом."""

    def __init__(self, message: str, *, needs_2fa: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.needs_2fa = needs_2fa


# ------------------------------------------------------------------ HTTP ----
def _request(url: str, *, data: bytes = None, headers: dict = None,
             method: str = None, timeout: float = 20, opener=None) -> tuple:
    """Возвращает (status, headers, body). Сетевые сбои → SkinError."""
    hdrs = {"User-Agent": USER_AGENT, "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}
    hdrs.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=hdrs,
                                     method=method)
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    try:
        with open_fn(request, timeout=timeout) as response:
            return (int(getattr(response, "status", 200) or 200),
                    dict(response.headers), response.read())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:  # noqa: BLE001
            body = b""
        return int(exc.code or 0), dict(exc.headers or {}), body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise SkinError("Нет связи с Ely.by: %s" % reason) from None


def _json(body: bytes):
    try:
        return json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return None


def _https(url: str) -> str:
    url = str(url or "").strip()
    if url.startswith("http://") and ("ely.by" in url or "mojang.com" in url):
        return "https://" + url[7:]
    return url


# -------------------------------------------------------------- textures ----
def _textures_from_properties(properties) -> dict:
    """Достаёт текстуры из properties профиля Minecraft (base64 JSON)."""
    import base64
    for prop in properties or ():
        if not isinstance(prop, dict) or prop.get("name") != "textures":
            continue
        try:
            raw = base64.b64decode(str(prop.get("value") or ""))
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, TypeError):
            continue
        textures = (data or {}).get("textures") or {}
        skin = textures.get("SKIN") or {}
        cape = textures.get("CAPE") or {}
        model = "classic"
        metadata = skin.get("metadata") or {}
        if str(metadata.get("model") or "").lower() == "slim":
            model = "slim"
        return {"skin_url": _https(skin.get("url") or ""), "model": model,
                "cape_url": _https(cape.get("url") or "")}
    return {}


def fetch_textures(nickname: str = "", uuid: str = "", provider: str = "ely",
                   timeout: float = 20.0, cache_bust: bool = False) -> dict:
    """Возвращает {"skin_url", "model", "cape_url"} для игрока (или {}).

    Сначала открытый сервис скинов Ely.by, затем профиль аккаунта
    (Ely.by authserver для ely-аккаунта, Mojang — для Microsoft).
    """
    nickname = (nickname or "").strip()
    uuid = (uuid or "").strip()
    stamp = ("?t=%d" % int(time.time() * 1000)) if cache_bust else ""
    result = {"skin_url": "", "model": "classic", "cape_url": ""}

    def take(candidate: dict) -> bool:
        if not candidate:
            return False
        if candidate.get("skin_url") or candidate.get("cape_url"):
            result.update(candidate)
            if not result.get("model"):
                result["model"] = "classic"
            return True
        return False

    if nickname:
        quoted = urllib.parse.quote(nickname, safe="")
        # 1. /textures/<nick> — JSON с SKIN и metadata.model
        try:
            status, _h, body = _request(
                "%s/textures/%s%s" % (SKINSYSTEM, quoted, stamp),
                headers={"Accept": "application/json",
                         "User-Agent": LAUNCHER_UA}, timeout=timeout)
            if status == 200:
                data = _json(body) or {}
                skin = data.get("SKIN") or {}
                cape = data.get("CAPE") or {}
                model = "classic"
                if str(((skin.get("metadata") or {}).get("model")
                        or "")).lower() == "slim":
                    model = "slim"
                if take({"skin_url": _https(skin.get("url") or ""),
                         "model": model,
                         "cape_url": _https(cape.get("url") or "")}):
                    return result
        except SkinError:
            pass
        # 2. /profile/<nick> — как профиль Mojang, но по нику
        try:
            status, _h, body = _request(
                "%s/profile/%s%s" % (SKINSYSTEM, quoted, stamp),
                headers={"Accept": "application/json",
                         "User-Agent": LAUNCHER_UA}, timeout=timeout)
            if status == 200:
                data = _json(body) or {}
                if take(_textures_from_properties(data.get("properties"))):
                    return result
        except SkinError:
            pass

    raw_uuid = uuid.replace("-", "").strip().lower()
    if raw_uuid:
        urls = []
        if provider != "microsoft":
            urls.append("%s/api/authlib-injector/sessionserver/session/"
                        "minecraft/profile/%s" % (AUTHSERVER, raw_uuid))
        urls.append("%s/session/minecraft/profile/%s"
                    % (MOJANG_SESSION, raw_uuid))
        for url in urls:
            try:
                status, _h, body = _request(
                    url + stamp,
                    headers={"Accept": "application/json",
                             "User-Agent": LAUNCHER_UA}, timeout=timeout)
                if status != 200:
                    continue
                data = _json(body) or {}
                if take(_textures_from_properties(data.get("properties"))):
                    return result
            except SkinError:
                continue

    if nickname:
        # 3. Прямая ссылка на текстуру скина в Skin System
        result["skin_url"] = "%s/skins/%s.png" % (
            SKINSYSTEM, urllib.parse.quote(nickname, safe=""))
        result["model"] = "classic"
    return result if result.get("skin_url") or result.get("cape_url") else {}


# ------------------------------------------------------------ PNG скина -----
def normalize_skin(image) -> Image.Image:
    """Приводит PNG скина к RGBA 64×64 (старый формат 64×32 дополняется)."""
    if not isinstance(image, Image.Image):
        image = Image.open(io.BytesIO(image))
    if image.format not in (None, "PNG"):
        raise SkinError("Нужен файл PNG со скином Minecraft.")
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    if image.size == (64, 64):
        return image
    if image.size == (64, 32):
        # Старый формат: левые конечности — зеркало правых
        result = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        result.paste(image, (0, 0))
        result.paste(image.crop((0, 16, 16, 32)), (16, 48))
        result.paste(image.crop((40, 16, 56, 32)), (32, 48))
        return result
    raise SkinError("Скин должен быть 64×64 или 64×32 пикселей (у файла %d×%d)."
                    % image.size)


def load_skin_bytes(data: bytes) -> Image.Image:
    """Проверяет PNG-данные скина и возвращает нормализованное изображение."""
    if not data:
        raise SkinError("Пустой файл скина.")
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception:  # noqa: BLE001
        raise SkinError("Не удалось прочитать PNG со скином.") from None
    if (image.format or "").upper() != "PNG":
        raise SkinError("Нужен файл PNG со скином Minecraft.")
    return normalize_skin(image)


def validate_skin_file(path) -> tuple:
    """Читает файл скина: возвращает (bytes, PIL.Image 64×64)."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SkinError("Не удалось прочитать файл: %s" % exc) from None
    if len(data) > SKIN_MAX_BYTES:
        raise SkinError("Файл больше 192 КБ — сайт Ely.by такой скин не "
                        "примет. Уменьшите размер PNG.")
    return data, load_skin_bytes(data)


def download_skin(url: str, timeout: float = 20.0) -> Image.Image:
    status, _h, body = _request(_https(url), headers={
        "Accept": "image/png,image/*;q=0.8", "User-Agent": LAUNCHER_UA},
        timeout=timeout)
    if status != 200 or not body:
        raise SkinError("Не удалось скачать текстуру скина (код %s)." % status)
    return load_skin_bytes(body)


def face_avatar(skin: Image.Image, size: int) -> Image.Image:
    """Круглая аватарка-лицо из скина (с учётом слоя шляпы)."""
    skin = normalize_skin(skin)
    face = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    face.paste(skin.crop((8, 8, 16, 16)), (0, 0))
    hat = skin.crop((40, 8, 48, 16))
    face = Image.alpha_composite(face, hat)
    scale = 4
    side = max(8, int(size)) * scale
    big = face.resize((side, side), Image.NEAREST)
    mask = Image.new("L", (side, side), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((0, 0, side - 1, side - 1), fill=255)
    out = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    out.paste(big, (0, 0), mask)
    return out.resize((int(size), int(size)), Image.LANCZOS)


# ------------------------------------------------------- 3D-превью скина ---
# Геометрия модели игрока (в пикселях скина): x — вправо от зрителя,
# y — вверх (ноги на 0, макушка на 32), z — на зрителя (лицо на +z).
def _part(x0, x1, y0, y1, z0, z1, uv, bw, bh, bd, inflate=0.0):
    return {"x0": x0 - inflate, "x1": x1 + inflate,
            "y0": y0 - inflate, "y1": y1 + inflate,
            "z0": z0 - inflate, "z1": z1 + inflate,
            "uv": uv, "bw": bw, "bh": bh, "bd": bd}


def _parts(slim: bool) -> list:
    arm_w = 3 if slim else 4
    arm_rx0 = -4 - arm_w
    arm_lx1 = 4 + arm_w
    base = [
        _part(-4, 4, 24, 32, -4, 4, (0, 0), 8, 8, 8),          # голова
        _part(-4, 4, 12, 24, -2, 2, (16, 16), 8, 12, 4),       # корпус
        _part(arm_rx0, -4, 12, 24, -2, 2, (40, 16),
              arm_w, 12, 4),                                    # правая рука
        _part(4, arm_lx1, 12, 24, -2, 2, (32, 48),
              arm_w, 12, 4),                                    # левая рука
        _part(-4, 0, 0, 12, -2, 2, (0, 16), 4, 12, 4),         # правая нога
        _part(0, 4, 0, 12, -2, 2, (16, 48), 4, 12, 4),         # левая нога
    ]
    outer = [
        _part(-4, 4, 24, 32, -4, 4, (32, 0), 8, 8, 8, 0.5),
        _part(-4, 4, 12, 24, -2, 2, (16, 32), 8, 12, 4, 0.25),
        _part(arm_rx0, -4, 12, 24, -2, 2, (40, 32),
              arm_w, 12, 4, 0.25),
        _part(4, arm_lx1, 12, 24, -2, 2, (48, 48),
              arm_w, 12, 4, 0.25),
        _part(-4, 0, 0, 12, -2, 2, (0, 32), 4, 12, 4, 0.25),
        _part(0, 4, 0, 12, -2, 2, (0, 48), 4, 12, 4, 0.25),
    ]
    return base + outer


def _box_faces(part: dict) -> list:
    """Грани параллелепипеда: текстурный прямоугольник и 4 угла (TL,TR,BR,BL)."""
    x0, x1 = part["x0"], part["x1"]
    y0, y1 = part["y0"], part["y1"]
    z0, z1 = part["z0"], part["z1"]
    ox, oy = part["uv"]
    w, h, d = part["bw"], part["bh"], part["bd"]
    # Раскладка текстуры: [верх][низ] / [право][перед][лево][зад]
    rects = {
        "top": (ox + d, oy, w, d),
        "bottom": (ox + d + w, oy, w, d),
        "right": (ox, oy + d, d, h),
        "front": (ox + d, oy + d, w, h),
        "left": (ox + d + w, oy + d, d, h),
        "back": (ox + d + w + d, oy + d, w, h),
    }
    corners = {
        "front": [(x0, y1, z1), (x1, y1, z1), (x1, y0, z1), (x0, y0, z1)],
        "back": [(x1, y1, z0), (x0, y1, z0), (x0, y0, z0), (x1, y0, z0)],
        "right": [(z0, y1, x0), (z1, y1, x0), (z1, y0, x0), (z0, y0, x0)],
        "left": [(z1, y1, x1), (z0, y1, x1), (z0, y0, x1), (z1, y0, x1)],
        "top": [(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)],
        "bottom": [(x1, y0, z0), (x0, y0, z0), (x0, y0, z1), (x1, y0, z1)],
    }
    # «right»/«left» выше заданы как (z, y, x) — превращаем в (x, y, z)
    corners["right"] = [(x0, y, z) for z, y, _x in corners["right"]]
    corners["left"] = [(x1, y, z) for z, y, _x in corners["left"]]
    normals = {
        "front": (0.0, 0.0, 1.0), "back": (0.0, 0.0, -1.0),
        "right": (-1.0, 0.0, 0.0), "left": (1.0, 0.0, 0.0),
        "top": (0.0, 1.0, 0.0), "bottom": (0.0, -1.0, 0.0),
    }
    faces = []
    for name in ("front", "back", "right", "left", "top", "bottom"):
        faces.append({"name": name, "rect": rects[name],
                      "points": corners[name], "normal": normals[name]})
    return faces


def _rotate(point, yaw: float, pitch: float) -> tuple:
    x, y, z = point
    cy, sy = math.cos(yaw), math.sin(yaw)
    x1 = x * cy + z * sy
    z1 = -x * sy + z * cy
    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp - z1 * sp
    z2 = y * sp + z1 * cp
    return x1, y2, z2


_LIGHT = (0.32, 0.72, 0.61)


def _shade_factor(normal, yaw: float, pitch: float) -> float:
    nx, ny, nz = _rotate(normal, yaw, pitch)
    dot = nx * _LIGHT[0] + ny * _LIGHT[1] + nz * _LIGHT[2]
    return 0.64 + 0.36 * max(0.0, dot)


def _padded_face(skin: Image.Image, rect: tuple) -> Image.Image:
    """Текстура грани с запасом в 1 пиксель по краям (чтобы не было швов)."""
    u, v, w, h = rect
    face = skin.crop((u, v, u + w, v + h))
    padded = Image.new("RGBA", (w + 2, h + 2), (0, 0, 0, 0))
    padded.paste(face, (1, 1))
    pixels = face.load()
    out = padded.load()
    for i in range(w):
        out[i + 1, 0] = pixels[i, 0]
        out[i + 1, h + 1] = pixels[i, h - 1]
    for j in range(h):
        out[0, j + 1] = pixels[0, j]
        out[w + 1, j + 1] = pixels[w - 1, j]
    out[0, 0] = pixels[0, 0]
    out[w + 1, 0] = pixels[w - 1, 0]
    out[0, h + 1] = pixels[0, h - 1]
    out[w + 1, h + 1] = pixels[w - 1, h - 1]
    return padded


def render_skin(skin: Image.Image, slim: bool = False, yaw: float = 25.0,
                pitch: float = 10.0, width: int = 240, height: int = 320,
                zoom: float = 1.0, supersample: int = 3) -> Image.Image:
    """Рисует 3D-превью скина (орфографическая проекция, сортировка граней).

    yaw и pitch — в градусах: yaw вращает вокруг оси Y, pitch наклоняет
    модель (положительный — взгляд сверху). Возвращает RGBA-картинку.
    """
    skin = normalize_skin(skin)
    width, height = max(32, int(width)), max(32, int(height))
    ss = max(1, int(supersample))
    w, h = width * ss, height * ss
    yaw_r, pitch_r = math.radians(yaw), math.radians(pitch)
    scale = min(w / 23.0, h / 38.5) * zoom
    cx, cy = w / 2.0, h / 2.0

    faces = []
    for part in _parts(bool(slim)):
        for face in _box_faces(part):
            nx, ny, nz = _rotate(face["normal"], yaw_r, pitch_r)
            if nz <= 0.02:
                continue
            projected = []
            depths = []
            for point in face["points"]:
                rx, ry, rz = _rotate((point[0], point[1] - 16.0, point[2]),
                                     yaw_r, pitch_r)
                projected.append((cx + rx * scale, cy - ry * scale))
                depths.append(rz)
            depth = sum(depths) / len(depths)
            faces.append((depth, face, projected))
    faces.sort(key=lambda item: item[0])

    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    face_cache = {}
    for depth, face, projected in faces:
        rect = face["rect"]
        if rect not in face_cache:
            padded = _padded_face(skin, rect)
            factor = _shade_factor(face["normal"], yaw_r, pitch_r)
            if factor < 0.999:
                r, g, b, a = padded.split()
                r = r.point(lambda value, f=factor: int(value * f))
                g = g.point(lambda value, f=factor: int(value * f))
                b = b.point(lambda value, f=factor: int(value * f))
                padded = Image.merge("RGBA", (r, g, b, a))
            face_cache[rect] = (padded, padded.getchannel("A").getbbox())
        padded, alpha_box = face_cache[rect]
        if alpha_box is None:
            continue  # грань полностью прозрачная
        u, v, fw, fh = rect
        tl, tr, br, bl = projected
        # Параллелограмм: дублируем TR/BL на случай погрешностей проекции
        dux, duy = (tr[0] - tl[0]) / fw, (tr[1] - tl[1]) / fw
        dvx, dvy = (bl[0] - tl[0]) / fh, (bl[1] - tl[1]) / fh
        det = dux * dvy - dvx * duy
        if abs(det) < 1e-6:
            continue
        inv = (dvy / det, -dvx / det, -duy / det, dux / det)
        xs = [tl[0], tr[0], br[0], bl[0]]
        ys = [tl[1], tr[1], br[1], bl[1]]
        bx0 = max(0, int(math.floor(min(xs))) - 1)
        by0 = max(0, int(math.floor(min(ys))) - 1)
        bx1 = min(w, int(math.ceil(max(xs))) + 1)
        by1 = min(h, int(math.ceil(max(ys))) + 1)
        if bx1 <= bx0 or by1 <= by0:
            continue
        bw, bh = bx1 - bx0, by1 - by0
        # PIL сэмплирует исходник в точке (x, y) выходного пикселя. Центр
        # пикселя (x+0.5, y+0.5); исходник дополнен полем в 1 тексел.
        c0 = inv[0] * (bx0 + 0.5 - tl[0]) + inv[1] * (by0 + 0.5 - tl[1]) + 1.0
        c1 = inv[2] * (bx0 + 0.5 - tl[0]) + inv[3] * (by0 + 0.5 - tl[1]) + 1.0
        coeffs = (inv[0], inv[1], c0, inv[2], inv[3], c1)
        mapped = padded.transform((bw, bh), Image.AFFINE, coeffs,
                                  resample=Image.NEAREST)
        mask = Image.new("L", (bw, bh), 0)
        draw = ImageDraw.Draw(mask)
        poly = [(px - bx0, py - by0) for px, py in projected]
        draw.polygon(poly, fill=255, outline=255)
        alpha = ImageChops.multiply(mapped.getchannel("A"), mask)
        canvas.paste(mapped, (bx0, by0), alpha)

    if ss > 1:
        canvas = canvas.resize((width, height), Image.LANCZOS)
    return canvas


# ------------------------------------------------- смена скина на Ely.by ----
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_LOGIN_ERRORS = {
    "error.login_not_exist": "Аккаунт Ely.by с таким логином не найден.",
    "error.password_incorrect": "Неверный пароль Ely.by.",
    "error.login_required": "Введите логин Ely.by.",
    "error.password_required": "Введите пароль Ely.by.",
    "error.account_not_activated": "Аккаунт Ely.by не активирован — "
                                   "подтвердите e-mail на сайте.",
    "error.totp_required": "Аккаунт защищён 2FA — введите код из "
                           "приложения-аутентификатора.",
    "error.totp_incorrect": "Неверный код 2FA.",
}


def _login_error(data) -> SkinError:
    data = data if isinstance(data, dict) else {}
    errors = data.get("errors") or {}
    code = ""
    if isinstance(errors, dict):
        for value in errors.values():
            if value:
                code = str(value)
                break
    code = code or str(data.get("error") or data.get("message") or "")
    needs_2fa = code in ("error.totp_required", "error.totp_incorrect")
    text = _LOGIN_ERRORS.get(code)
    if text is None:
        text = ("Ely.by: %s" % code) if code else \
            "Не удалось войти в аккаунт Ely.by."
    if code == "error.password_incorrect":
        needs_2fa = False
    return SkinError(text, needs_2fa=needs_2fa)


def _site_headers(content_type: str = "", referer: str = "") -> dict:
    headers = {"Accept": "application/json, text/plain, */*",
               "Origin": SITE, "Referer": referer or (SITE + "/"),
               "X-Requested-With": "XMLHttpRequest"}
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _account_headers(token: str = "") -> dict:
    headers = {"Accept": "application/json", "Origin": ACCOUNTS,
               "Referer": ACCOUNTS + "/", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def _find_skin_id(payload) -> int:
    """Ищет ID загруженного скина в ответе legacy-API (формат менялся)."""
    if isinstance(payload, dict):
        for key in ("id", "skinId", "skin_id", "skinID"):
            value = payload.get(key)
            if isinstance(value, (int, str)) and str(value).isdigit():
                return int(value)
        for key in ("skin", "extra", "data", "result"):
            value = payload.get(key)
            found = _find_skin_id(value)
            if found:
                return found
        for key in ("url", "redirectUrl", "redirect_url", "location"):
            value = payload.get(key)
            if isinstance(value, str):
                match = re.search(r"/skins?/s?(\d+)", value)
                if match:
                    return int(match.group(1))
    return 0


def _legacy_error(payload, status: int) -> str:
    text = ""
    if isinstance(payload, dict):
        text = str(payload.get("error") or payload.get("message") or "")
    if text == "error_login":
        return "Сайт Ely.by не принял сессию — попробуйте ещё раз."
    if text:
        return "Ely.by отклонил запрос: %s" % text
    return "Ely.by вернул ошибку (код %s)." % status


def change_skin(login: str, password: str, png_bytes: bytes,
                totp: str = "", timeout: float = 30.0,
                log=None) -> dict:
    """Загружает PNG-скин на Ely.by и надевает его на аккаунт.

    Пароль используется только для получения сессии сайта и не сохраняется.
    Возвращает {"skin_id": int, "nickname": str}. Ошибки — SkinError
    (needs_2fa=True, если нужен код двухфакторной аутентификации).
    """
    login = (login or "").strip()
    password = password or ""
    if not login or not password:
        raise SkinError("Введите логин и пароль Ely.by.")
    if len(png_bytes) > SKIN_MAX_BYTES:
        raise SkinError("Файл больше 192 КБ — сайт Ely.by такой скин не примет.")
    log = log or (lambda _text: None)

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    raw = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar), _NoRedirect)

    # 1. Старт входа на сайте: ely.by перенаправляет на account.ely.by
    log("Ely.by: начинаю вход на сайт…")
    status, headers, _body = _request(
        SITE + "/authorization/login",
        headers={"Accept": "text/html,application/xhtml+xml"},
        timeout=timeout, opener=raw)
    location = headers.get("Location") or headers.get("location") or ""
    if status not in (301, 302, 303, 307, 308) or not location:
        raise SkinError("Сайт Ely.by не предложил вход (код %s)." % status)
    parsed = urllib.parse.urlparse(location)
    host = (parsed.hostname or "").lower()
    if not host.endswith("account.ely.by"):
        raise SkinError("Неожиданный адрес входа Ely.by: %s" % host)
    client_id = parsed.path.rstrip("/").rsplit("/", 1)[-1] or "ely"
    query = urllib.parse.parse_qs(parsed.query)
    scope = (query.get("scope") or ["account_info account_email"])[0]
    scope = " ".join(part for part in re.split(r"[,\s]+", scope) if part)
    state = (query.get("state") or [""])[0]
    redirect_uri = (query.get("redirect_uri")
                    or [SITE + "/authorization/oauth"])[0]
    response_type = (query.get("response_type") or ["code"])[0]
    params = {"client_id": client_id, "scope": scope, "state": state,
              "redirect_uri": redirect_uri, "response_type": response_type}

    # 2. Логин в аккаунтах Ely.by (пароль не сохраняется)
    log("Ely.by: проверяю логин и пароль…")
    payload = {"login": login, "password": password, "rememberMe": True}
    if (totp or "").strip():
        payload["totp"] = totp.strip()
    status, _h, body = _request(
        ACCOUNTS + "/api/authentication/login",
        data=json.dumps(payload).encode("utf-8"),
        headers=_account_headers(),
        method="POST", timeout=timeout, opener=opener)
    data = _json(body)
    if status != 200 or not isinstance(data, dict) \
            or data.get("success") is False or not (
                data.get("access_token") or data.get("token")):
        raise _login_error(data)
    token = str(data.get("access_token") or data.get("token"))

    # 3. Подтверждаем доступ приложению ely.by (OAuth2)
    log("Ely.by: подтверждаю вход…")
    status, _h, body = _request(
        ACCOUNTS + "/api/oauth2/v1/complete?" + urllib.parse.urlencode(params),
        data=json.dumps({"accept": True}).encode("utf-8"),
        headers=_account_headers(token), method="POST", timeout=timeout,
        opener=opener)
    data = _json(body)
    if status != 200 or not isinstance(data, dict):
        raise SkinError("Ely.by не подтвердил вход (код %s)." % status)
    redirect = str(data.get("redirectUri") or
                   ((data.get("extra") or {}).get("redirectUri")
                    if isinstance(data.get("extra"), dict) else "") or "")
    if not redirect:
        raise SkinError("Ely.by не выдал ссылку входа. %s"
                        % _login_error(data).message)
    check = urllib.parse.urlparse(redirect)
    if not (check.hostname or "").lower().endswith("ely.by"):
        raise SkinError("Ely.by вернул неожиданную ссылку входа.")

    # 4. Переходим по ссылке — сайт выдаёт cookie-сессию
    status, _h, body = _request(
        redirect, headers={"Accept": "text/html,application/xhtml+xml"},
        timeout=timeout, opener=opener)
    status, _h, home = _request(
        SITE + "/", headers={"Accept": "text/html,application/xhtml+xml"},
        timeout=timeout, opener=opener)
    html = home.decode("utf-8", "replace")
    match = re.search(r'alight\.service\.currentUser\s*=\s*\{[^}]*"id"\s*:'
                      r'\s*(\d+)', html)
    if status != 200 or not match or int(match.group(1)) <= 0:
        raise SkinError("Не удалось войти на сайт Ely.by — сессия не "
                        "создана. Попробуйте сменить скин на сайте.")
    nickname = ""
    nick_match = re.search(r'"nickname"\s*:\s*"([^"]*)"', html)
    if nick_match:
        nickname = nick_match.group(1)

    # 5. Загружаем PNG в галерею скинов
    log("Ely.by: загружаю скин…")
    boundary = "----MCLauncher" + uuid.uuid4().hex
    head = ("--%s\r\nContent-Disposition: form-data; name=\"file\"; "
            "filename=\"skin.png\"\r\nContent-Type: image/png\r\n\r\n"
            % boundary).encode("utf-8")
    tail = ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    status, _h, body = _request(
        SITE + "/api/legacy/skins", data=head + png_bytes + tail,
        headers=_site_headers(
            "multipart/form-data; boundary=" + boundary,
            SITE + "/skins/add"),
        method="POST", timeout=timeout, opener=opener)
    uploaded = _json(body)
    if status not in (200, 201) or not isinstance(uploaded, dict) \
            or uploaded.get("error"):
        raise SkinError(_legacy_error(uploaded, status))
    skin_id = _find_skin_id(uploaded)
    if not skin_id:
        raise SkinError("Скин загружен, но Ely.by не сообщил его ID. "
                        "Откройте сайт Ely.by и наденьте скин вручную.")

    # 6. Надеваем скин на аккаунт
    log("Ely.by: надеваю скин…")
    status, _h, body = _request(
        SITE + "/api/legacy/users/skin",
        data=json.dumps({"skinId": skin_id}).encode("utf-8"),
        headers=_site_headers("application/json",
                              SITE + "/skins/s%d" % skin_id),
        method="PUT", timeout=timeout, opener=opener)
    applied = _json(body) if body else {}
    if status not in (200, 204) or (isinstance(applied, dict)
                                    and applied.get("error")):
        raise SkinError(_legacy_error(applied, status))
    log("Ely.by: скин обновлён ✔")
    return {"skin_id": skin_id, "nickname": nickname}


# ---------------------------------------------------------- мини-утилиты ----
def short_uuid(value: str) -> str:
    value = (value or "").replace("-", "")
    if len(value) == 32:
        return "%s-%s-%s-%s-%s" % (value[:8], value[8:12], value[12:16],
                                   value[16:20], value[20:])
    return value
