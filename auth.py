# -*- coding: utf-8 -*-
"""Авторизация Ely.by: Yggdrasil-протокол, 2FA и authlib-injector.

Пароль никогда не сохраняется — только accessToken, зашифрованный
средствами Windows (DPAPI) и привязанный к текущему пользователю.
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

AUTH_SERVER = "https://authserver.ely.by"
AUTH_URL = AUTH_SERVER + "/auth/"
# Метаданные authlib-injector для Ely.by (этот URL подставляется в javaagent).
METADATA_URL = AUTH_SERVER + "/api/authlib-injector"
INJECTOR_LATEST = "https://authlib-injector.yushi.moe/artifact/latest.json"
USER_AGENT = "MC-Launcher/1.0 (Ely.by)"

# Microsoft OAuth 2.0: поток кода устройства (без секрета и редирект-сервера).
MS_DEVICE_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/devicecode"
MS_TOKEN_URL = "https://login.microsoftonline.com/consumers/oauth2/v2.0/token"
MS_SCOPE = "XboxLive.signin offline_access"
XBOX_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
MC_XBOX_LOGIN_URL = "https://api.minecraftservices.com/authentication/login_with_xbox"
MC_PROFILE_URL = "https://api.minecraftservices.com/minecraft/profile"

TWO_FACTOR_MARKER = "two factor"


class AuthError(Exception):
    """Ошибка входа/сессии Ely.by с человекочитаемым текстом."""

    def __init__(self, message: str, *, needs_2fa: bool = False,
                 network: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.needs_2fa = needs_2fa
        self.network = network


# ---------------------------------------------------------------- DPAPI -----
if os.name == "nt":
    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_ulong),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _CRYPTPROTECT_UI_FORBIDDEN = 0x1

    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data, len(data))
        blob = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
        return blob, buffer

    def _dpapi(data: bytes, encrypt: bool) -> bytes:
        source, _keep = _blob(data)
        result = _Blob()
        func = _crypt32.CryptProtectData if encrypt else _crypt32.CryptUnprotectData
        if not func(ctypes.byref(source), None, None, None, None,
                    _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result)):
            raise OSError("DPAPI error %d" % ctypes.get_last_error())
        try:
            return ctypes.string_at(result.pbData, result.cbData)
        finally:
            _kernel32.LocalFree(result.pbData)

    def protect(text: str) -> str:
        return "dpapi:" + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")

    def unprotect(value: str) -> str:
        if value.startswith("dpapi:"):
            raw = base64.b64decode(value[6:].encode("ascii"))
            return _dpapi(raw, False).decode("utf-8")
        if value.startswith("plain:"):
            return value[6:]
        return value
else:  # pragma: no cover - лаунчер ориентирован на Windows
    def protect(text: str) -> str:
        return "plain:" + base64.b64encode(text.encode("utf-8")).decode("ascii")

    def unprotect(value: str) -> str:
        if value.startswith("plain:"):
            return base64.b64decode(value[6:].encode("ascii")).decode("utf-8")
        return value


def dashed_uuid(raw: str) -> str:
    raw = (raw or "").replace("-", "")
    if len(raw) != 32:
        return raw
    return "%s-%s-%s-%s-%s" % (raw[:8], raw[8:12], raw[12:16],
                               raw[16:20], raw[20:])


# --------------------------------------------------------------- account ----
@dataclass
class Account:
    name: str
    uuid: str
    access_token: str
    client_token: str
    provider: str = "ely"
    refresh_token: str = ""
    client_id: str = ""
    xuid: str = ""

    @property
    def is_microsoft(self) -> bool:
        return self.provider == "microsoft"

    def to_config(self) -> dict:
        data = {
            "provider": self.provider,
            "name": self.name,
            "uuid": self.uuid,
            "token": protect(self.access_token),
            "client_token": self.client_token,
        }
        if self.is_microsoft:
            data["refresh_token"] = protect(self.refresh_token)
            data["client_id"] = self.client_id
            data["xuid"] = self.xuid
        return data

    @classmethod
    def from_config(cls, data: dict) -> "Account":
        token = unprotect(str(data.get("token") or ""))
        if not token:
            raise ValueError("no token")
        provider = str(data.get("provider") or "ely").strip().lower()
        if provider not in ("ely", "microsoft"):
            provider = "ely"
        refresh_token = unprotect(str(data.get("refresh_token") or ""))
        return cls(name=str(data.get("name") or "Player"),
                   uuid=str(data.get("uuid") or ""),
                   access_token=token,
                   client_token=str(data.get("client_token") or uuid.uuid4()),
                   provider=provider,
                   refresh_token=refresh_token,
                   client_id=str(data.get("client_id") or ""),
                   xuid=str(data.get("xuid") or ""))


# ------------------------------------------------------------------ http ----
def _post(path: str, payload: dict, *, timeout: float = 25) -> dict:
    url = AUTH_URL + path.lstrip("/")
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "Accept": "application/json",
                 "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        message = ""
        try:
            message = (json.loads(raw.decode("utf-8")) or {}).get("errorMessage", "")
        except (ValueError, UnicodeDecodeError):
            pass
        raise _translate_error(message, exc.code) from None
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise AuthError("Нет связи с Ely.by: %s" % reason, network=True) from None
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise AuthError("Ely.by вернул неожиданный ответ") from None


def _translate_error(message: str, status: int) -> AuthError:
    low = (message or "").lower()
    if TWO_FACTOR_MARKER in low:
        return AuthError("Аккаунт защищён двухфакторной аутентификацией. "
                         "Введите код из приложения-аутентификатора.",
                         needs_2fa=True)
    if "invalid credentials" in low or "invalid password" in low:
        return AuthError("Неверный логин или пароль.")
    if "invalid token" in low or "token" in low and status in (401, 403):
        return AuthError("Сессия Ely.by истекла — войдите заново.")
    if status >= 500:
        return AuthError("Сервер Ely.by временно недоступен (код %d)." % status)
    if message:
        return AuthError(message)
    return AuthError("Ошибка Ely.by (код %d)." % status)


# ------------------------------------------------------------------- API ----
def login(username: str, password: str, totp: str = "") -> Account:
    """Вход по e-mail/нику. При 2FA пароль склеивается как password:token."""
    username = (username or "").strip()
    password = password or ""
    if not username or not password:
        raise AuthError("Введите логин и пароль.")
    client_token = uuid.uuid4().hex
    secret = password
    if totp.strip():
        secret = password + ":" + totp.strip()

    try:
        data = _post("authenticate", {
            "agent": {"name": "Minecraft", "version": 1},
            "username": username,
            "password": secret,
            "clientToken": client_token,
            "requestUser": False,
        })
    except AuthError as exc:
        if (totp.strip() and exc.message == "Неверный логин или пароль."):
            raise AuthError("Неверный логин, пароль или код 2FA.") from None
        raise
    profile = data.get("selectedProfile") or {}
    if not profile.get("id"):
        raise AuthError("У аккаунта нет игрового профиля Minecraft.")
    return Account(name=profile.get("name") or username,
                   uuid=dashed_uuid(profile["id"]),
                   access_token=data["accessToken"],
                   client_token=data.get("clientToken") or client_token)


def validate(account: Account) -> bool:
    """True — токен ещё действителен; False — нужен refresh."""
    try:
        _post("validate", {"accessToken": account.access_token,
                           "clientToken": account.client_token})
        return True
    except AuthError as exc:
        if exc.network:
            raise
        return False


def refresh(account: Account) -> Account:
    data = _post("refresh", {"accessToken": account.access_token,
                             "clientToken": account.client_token,
                             "requestUser": False})
    profile = data.get("selectedProfile") or {}
    return Account(
        name=profile.get("name") or account.name,
        uuid=dashed_uuid(profile.get("id") or account.uuid),
        access_token=data.get("accessToken") or account.access_token,
        client_token=data.get("clientToken") or account.client_token,
    )


def invalidate(account: Account) -> None:
    if getattr(account, "is_microsoft", False):
        return
    try:
        _post("invalidate", {"accessToken": account.access_token,
                             "clientToken": account.client_token})
    except AuthError:
        pass


def restore(account: Account) -> Account:
    """Проверяет сессию и при необходимости обновляет токен."""
    if getattr(account, "is_microsoft", False):
        return microsoft_refresh(account)
    if validate(account):
        return account
    return refresh(account)


# ------------------------------------------------------------ Microsoft -----
def _ms_request(url: str, payload: Optional[dict] = None,
                headers: Optional[dict] = None, timeout: float = 25,
                form: bool = False) -> tuple:
    """HTTP-запрос к сервисам Microsoft/Xbox/Minecraft.

    Возвращает (status, data) даже для HTTP-ошибок (тело разбирается как JSON).
    Сетевые сбои поднимают AuthError(network=True).
    """
    hdrs = {"Accept": "application/json", "User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    data = None
    if payload is not None:
        if form:
            data = urllib.parse.urlencode(payload).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(payload).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=hdrs,
                                     method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = int(getattr(response, "status", 200) or 200)
            raw = response.read()
    except urllib.error.HTTPError as exc:
        status = int(exc.code or 0)
        try:
            raw = exc.read()
        except Exception:  # noqa: BLE001
            raw = b""
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise AuthError("Нет связи с серверами Microsoft: %s" % reason,
                        network=True) from None
    if not raw:
        return status, {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _ms_oauth_error(data: dict, fallback: str) -> str:
    code = str((data or {}).get("error") or "")
    mapping = {
        "invalid_client": "Неверный client_id Microsoft или в приложении Azure "
                          "не включён поток устройства (Allow public client flows).",
        "unauthorized_client": "Приложение Azure не разрешает вход через "
                               "поток устройства.",
        "invalid_grant": "Сессия Microsoft истекла — войдите заново.",
        "expired_token": "Код входа истёк — начните вход заново.",
        "authorization_declined": "Вход через Microsoft отклонён.",
        "access_denied": "Вход через Microsoft отклонён.",
        "bad_verification_code": "Код входа недействителен — начните заново.",
        "invalid_request": "Некорректный запрос к Microsoft. Проверьте client_id.",
    }
    if code in mapping:
        return mapping[code]
    if code:
        return "%s (%s)" % (fallback, code)
    return fallback


def microsoft_start_device(client_id: str) -> dict:
    client_id = (client_id or "").strip()
    if not client_id:
        raise AuthError("Не указан client_id приложения Microsoft (Azure).")
    status, data = _ms_request(MS_DEVICE_URL,
                               {"client_id": client_id, "scope": MS_SCOPE},
                               form=True)
    if status != 200 or not data.get("device_code"):
        raise AuthError(_ms_oauth_error(
            data, "Не удалось начать вход через Microsoft (код %s)." % status))
    return {
        "device_code": str(data.get("device_code") or ""),
        "user_code": str(data.get("user_code") or ""),
        "verification_uri": str(data.get("verification_uri")
                                or data.get("verification_url")
                                or "https://microsoft.com/link"),
        "interval": max(1, int(data.get("interval") or 5)),
        "expires_in": max(60, int(data.get("expires_in") or 900)),
        "message": str(data.get("message") or ""),
    }


def _ms_wait(seconds: float, cancel=None, sleep=None) -> None:
    if sleep is not None:
        sleep(seconds)
    elif cancel is not None and hasattr(cancel, "wait"):
        cancel.wait(seconds)
    else:
        time.sleep(seconds)


def microsoft_poll_device(client_id: str, device_code: str, interval: int = 5,
                          cancel=None, timeout: float = 900,
                          sleep=None) -> dict:
    """Ждёт подтверждения кода пользователем; возвращает токены Microsoft."""
    deadline = time.monotonic() + float(timeout)
    delay = max(1, int(interval or 5))
    while True:
        if cancel is not None and cancel.is_set():
            raise AuthError("Вход через Microsoft отменён.")
        status, data = _ms_request(MS_TOKEN_URL, {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": client_id,
            "device_code": device_code,
        }, form=True)
        error = str(data.get("error") or "")
        if status == 200 and data.get("access_token"):
            return data
        if error == "authorization_pending":
            pass
        elif error == "slow_down":
            delay += 5
        elif error in ("expired_token", "authorization_declined",
                       "access_denied", "bad_verification_code"):
            raise AuthError(_ms_oauth_error(data, "Вход через Microsoft не удался."))
        elif error:
            raise AuthError(_ms_oauth_error(data, "Ошибка входа через Microsoft."))
        elif status != 200:
            raise AuthError("Microsoft вернул ошибку входа (код %s)." % status)
        if time.monotonic() + delay > deadline:
            raise AuthError("Код входа истёк — начните вход заново.")
        _ms_wait(delay, cancel=cancel, sleep=sleep)


def _xbox_authenticate(ms_access_token: str) -> tuple:
    status, data = _ms_request(XBOX_AUTH_URL, {
        "Properties": {
            "AuthMethod": "RPS",
            "SiteName": "user.auth.xboxlive.com",
            "RpsTicket": "d=" + ms_access_token,
        },
        "RelyingParty": "http://auth.xboxlive.com",
        "TokenType": "JWT",
    })
    token = str((data or {}).get("Token") or "")
    if status != 200 or not token:
        raise AuthError("Xbox Live не принял токен Microsoft (код %s)." % status)
    claims = ((data.get("DisplayClaims") or {}).get("xui") or [{}])[0] or {}
    return token, str(claims.get("uhs") or "")


def _xsts_authorize(xbl_token: str) -> tuple:
    status, data = _ms_request(XSTS_URL, {
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
        "RelyingParty": "rp://api.minecraftservices.com/",
        "TokenType": "JWT",
    })
    token = str((data or {}).get("Token") or "")
    claims = ((data or {}).get("DisplayClaims") or {}).get("xui") or [{}]
    xuid = str((claims[0] or {}).get("xid") or "")
    if status != 200 or not token:
        xerr = str((data or {}).get("XErr") or "")
        messages = {
            "2148916233": "У аккаунта Microsoft нет профиля Xbox — создайте его "
                          "на xbox.com, затем повторите вход.",
            "2148916235": "Xbox Live недоступен в вашем регионе.",
            "2148916236": "Требуется подтверждение возраста в аккаунте Microsoft.",
            "2148916237": "Требуется подтверждение возраста в аккаунте Microsoft.",
            "2148916238": "Детский аккаунт нужно добавить в семейную группу "
                          "Microsoft.",
            "2148916227": "Аккаунт Xbox заблокирован.",
        }
        raise AuthError(messages.get(xerr) or
                        "XSTS не авторизовал вход Xbox (код %s)."
                        % (xerr or status))
    return token, xuid


def _minecraft_from_xbox(xbl_token: str, uhs: str, xuid: str = "") -> dict:
    status, data = _ms_request(MC_XBOX_LOGIN_URL, {
        "identityToken": "XBL3.0 x=%s;%s" % (uhs, xbl_token),
    })
    mc_token = str((data or {}).get("access_token") or "")
    if status != 200 or not mc_token:
        raise AuthError("Minecraft Services не принял вход Xbox (код %s)."
                        % status)
    status, profile = _ms_request(MC_PROFILE_URL, headers={
        "Authorization": "Bearer " + mc_token})
    if status == 404:
        raise AuthError("У аккаунта Microsoft нет лицензии Minecraft: Java "
                        "Edition или не создан профиль на minecraft.net.")
    if status != 200 or not profile.get("id"):
        raise AuthError("Не удалось получить профиль Minecraft (код %s)."
                        % status)
    return {
        "access_token": mc_token,
        "name": str(profile.get("name") or "Player"),
        "uuid": dashed_uuid(str(profile["id"])),
        "xuid": xuid,
    }


def _microsoft_finish(client_id: str, tokens: dict,
                      previous: Optional[Account] = None) -> Account:
    ms_access = str((tokens or {}).get("access_token") or "")
    if not ms_access:
        raise AuthError("Microsoft не вернул токен доступа.")
    refresh_token = str(tokens.get("refresh_token")
                        or (previous.refresh_token if previous else "") or "")
    xbl_token, uhs = _xbox_authenticate(ms_access)
    xsts_token, xuid = _xsts_authorize(xbl_token)
    profile = _minecraft_from_xbox(xsts_token, uhs, xuid)
    return Account(name=profile["name"], uuid=profile["uuid"],
                   access_token=profile["access_token"], client_token="",
                   provider="microsoft", refresh_token=refresh_token,
                   client_id=client_id, xuid=profile.get("xuid") or xuid)


def microsoft_login(client_id: str, on_code=None, cancel=None,
                    timeout: Optional[float] = None, sleep=None) -> Account:
    """Полный вход через Microsoft: код устройства → Xbox → Minecraft."""
    info = microsoft_start_device(client_id)
    if on_code is not None:
        on_code(info)
    tokens = microsoft_poll_device(
        client_id, info["device_code"], info["interval"], cancel=cancel,
        timeout=timeout if timeout is not None else info["expires_in"],
        sleep=sleep)
    return _microsoft_finish(client_id.strip(), tokens)


def microsoft_refresh(account: Account) -> Account:
    refresh_token = (account.refresh_token or "").strip()
    client_id = (account.client_id or "").strip()
    if not refresh_token or not client_id:
        raise AuthError("Сессия Microsoft истекла — войдите заново.")
    status, data = _ms_request(MS_TOKEN_URL, {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
        "scope": MS_SCOPE,
    }, form=True)
    if status != 200 or not data.get("access_token"):
        raise AuthError(_ms_oauth_error(
            data, "Не удалось обновить сессию Microsoft — войдите заново."))
    return _microsoft_finish(client_id, data, previous=account)


# ----------------------------------------------------- authlib-injector -----
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_injector(launcher_dir: Path, *, log=lambda _m: None,
                    timeout: float = 30) -> Path:
    """Возвращает путь к актуальному authlib-injector.jar, скачивая его при необходимости."""
    launcher_dir = Path(launcher_dir)
    launcher_dir.mkdir(parents=True, exist_ok=True)

    request = urllib.request.Request(INJECTOR_LATEST,
                                     headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            info = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise AuthError("Не удалось получить authlib-injector: %s" % exc,
                        network=True) from None

    version = str(info.get("version") or "unknown")
    url = info.get("download_url")
    if not url:
        raise AuthError("В ответе authlib-injector нет ссылки на файл.")
    checksum = (info.get("checksums") or {}).get("sha256") or ""

    target = launcher_dir / ("authlib-injector-%s.jar" % version)
    if target.is_file() and target.stat().st_size > 0:
        if not checksum or _sha256(target) == checksum:
            return target
        try:
            target.unlink()
        except OSError:
            pass

    log("Скачиваю authlib-injector %s…" % version)
    part = target.with_suffix(".part")
    download = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(download, timeout=timeout) as response, \
                open(part, "wb") as handle:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                handle.write(chunk)
        if checksum and _sha256(part) != checksum:
            raise AuthError("authlib-injector скачался повреждённым (sha256).")
        os.replace(str(part), str(target))
    except (urllib.error.URLError, OSError) as exc:
        try:
            part.unlink()
        except OSError:
            pass
        raise AuthError("Не удалось скачать authlib-injector: %s" % exc,
                        network=True) from None
    return target


def jvm_args(jar_path: Path) -> list:
    """JVM-аргументы для подмены сессий Ely.by в клиенте."""
    return ["-javaagent:%s=%s" % (jar_path, METADATA_URL),
            "-Dauthlibinjector.side=client"]
