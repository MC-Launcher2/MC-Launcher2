# -*- coding: utf-8 -*-
"""ИИ-сборщик: запрос на естественном языке → проверенный план модов.

Нейросеть только предлагает тематику и названия модов. Реальную
совместимость, версии файлов и обязательные зависимости проверяет
Modrinth, поэтому модель не может «выдумать» несуществующий мод.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

import auth
import instances
import modrinth

TIMEOUT = 120
USER_AGENT = "MC-Launcher/1.5 (AI modpack builder)"

PROVIDER_ORDER = ("ollama", "openai", "deepseek", "openrouter", "custom")

PROVIDERS = {
    "ollama": {
        "label": "Ollama (локально)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "needs_key": False,
        "hint": "Запустите Ollama и скачайте модель: ollama pull qwen2.5:7b",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "needs_key": True,
        "hint": "Ключ: platform.openai.com/api-keys",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "needs_key": True,
        "hint": "Ключ: platform.deepseek.com",
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openai/gpt-4o-mini",
        "needs_key": True,
        "hint": "Ключ: openrouter.ai/keys",
    },
    "custom": {
        "label": "Другой (OpenAI-совместимый)",
        "base_url": "",
        "model": "",
        "needs_key": True,
        "hint": "Любой сервер с /chat/completions, например LM Studio",
    },
}

PC_CHOICES = ("Слабый ПК", "Средний ПК", "Мощный ПК")
COUNT_CHOICES = (8, 12, 16, 20)


class AIError(Exception):
    pass


def preset(provider: str) -> dict:
    return PROVIDERS.get(provider) or PROVIDERS["ollama"]


def provider_key(label: str) -> str:
    for key in PROVIDER_ORDER:
        if PROVIDERS[key]["label"] == label:
            return key
    return label if label in PROVIDERS else "ollama"


def provider_label(key: str) -> str:
    return preset(key)["label"]


def settings(cfg: dict) -> dict:
    """Достаёт настройки провайдера и расшифровывает ключ."""
    key = cfg.get("ai_provider") or "ollama"
    if key not in PROVIDERS:
        key = "ollama"
    base = preset(key)
    api_key = str(cfg.get("ai_api_key") or "")
    if api_key:
        try:
            api_key = auth.unprotect(api_key)
        except Exception:  # noqa: BLE001 - ключ мог быть сохранён вручную
            pass
    return {
        "provider": key,
        "label": base["label"],
        "base_url": str(cfg.get("ai_base_url") or base["base_url"]).strip(),
        "model": str(cfg.get("ai_model") or base["model"]).strip(),
        "api_key": api_key.strip(),
        "needs_key": bool(base["needs_key"]),
        "hint": base["hint"],
    }


def protect_key(key: str) -> str:
    key = (key or "").strip()
    return auth.protect(key) if key else ""


def ready(conf: dict) -> bool:
    if not conf.get("base_url") or not conf.get("model"):
        return False
    return bool(conf.get("api_key")) or not conf.get("needs_key")


def chat(base_url: str, model: str, api_key: str, messages: list,
         temperature: float = 0.4, timeout: int = TIMEOUT) -> str:
    """Один запрос к OpenAI-совместимому /chat/completions."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise AIError("Не указан адрес API")
    if not model:
        raise AIError("Не указана модель")
    url = base + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "stream": False,
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        if exc.code in (401, 403):
            raise AIError("Сервер отклонил ключ (HTTP %d). Проверьте "
                          "API-ключ и модель." % exc.code) from exc
        if exc.code == 404:
            raise AIError("Модель «%s» не найдена или адрес API неверен "
                          "(HTTP 404)." % model) from exc
        if exc.code == 429:
            raise AIError("Слишком много запросов (HTTP 429). "
                          "Попробуйте позже.") from exc
        raise AIError("Ошибка сервера ИИ: HTTP %d%s"
                      % (exc.code, (": " + detail) if detail else "")) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        text = str(reason)
        if "refused" in text.lower() or "10061" in text:
            raise AIError("Не удалось подключиться к %s. Для Ollama "
                          "проверьте, что она запущена." % base) from exc
        raise AIError("Нет связи с сервером ИИ: %s" % text) from exc
    except TimeoutError as exc:
        raise AIError("Сервер ИИ не ответил за %d секунд." % timeout) from exc
    try:
        answer = json.loads(raw.decode("utf-8", "replace"))
        content = answer["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise AIError("Сервер вернул неожиданный ответ") from exc
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
        content = "".join(parts)
    text = str(content or "").strip()
    if not text:
        raise AIError("Модель вернула пустой ответ")
    return text


def check(base_url: str, model: str, api_key: str) -> str:
    """Проверка подключения коротким запросом."""
    return chat(
        base_url, model, api_key,
        [{"role": "user", "content": "Ответь одним словом: OK"}],
        temperature=0, timeout=45)


def _json_from(text: str) -> dict:
    value = (text or "").strip()
    value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.I)
    value = re.sub(r"\s*```$", "", value)
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("нет JSON-объекта")
    data = json.loads(value[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON должен быть объектом")
    return data


def _system_prompt(version: str, loader: str, pc: str, count: int) -> str:
    return (
        "Ты — опытный составитель сборок Minecraft. Пользователь опишет "
        "желаемую сборку. Верни ТОЛЬКО валидный JSON без пояснений и "
        "markdown:\n"
        '{"title": "название до 40 символов", '
        '"summary": "1-2 предложения", '
        '"mods": [{"name": "Название", "query": "поисковый запрос или slug", '
        '"reason": "зачем нужен"}]}\n\n'
        "Правила:\n"
        "- Ровно %d модов в списке (без учёта зависимостей).\n"
        "- Только моды, которые есть на Modrinth для Minecraft %s и "
        "загрузчика %s.\n"
        "- Не добавляй библиотеки, API и обязательные зависимости — "
        "лаунчер добавит их сам.\n"
        "- Не добавляй шейдеры и ресурспаки.\n"
        "- Учитывай производительность: %s.\n"
        "- Избегай дублей и взаимоисключающих модов. Предпочитай "
        "популярные стабильные моды.\n"
        "- query — короткое английское название/slug, например sodium, "
        "create, jei, farmers-delight.\n"
        "- reason — короткая фраза на русском."
        % (count, version, loader, pc)
    )


def _clean_title(value: str, fallback: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return (text or fallback)[:40]


def _best_hit(query: str, hits: list, used: set) -> dict | None:
    needle = re.sub(r"[^a-z0-9]+", " ", (query or "").lower()).strip()
    best = None
    best_score = -1.0
    for hit in hits:
        pid = str(hit.get("project_id") or "")
        if not pid or pid in used:
            continue
        slug = str(hit.get("slug") or "").lower()
        title = str(hit.get("title") or "").lower()
        norm_slug = re.sub(r"[^a-z0-9]+", " ", slug).strip()
        norm_title = re.sub(r"[^a-z0-9]+", " ", title).strip()
        score = 0.0
        if needle and norm_slug == needle:
            score = 100
        elif needle and norm_title == needle:
            score = 95
        elif needle and needle in norm_slug:
            score = 60
        elif needle and needle in norm_title:
            score = 50
        else:
            score = 10
        downloads = hit.get("downloads") or 0
        try:
            score += min(float(downloads) / 2_000_000.0, 5.0)
        except (TypeError, ValueError):
            pass
        if score > best_score:
            best = hit
            best_score = score
    return best


def plan(prompt: str, version: str, loader: str, pc: str = "Средний ПК",
         count: int = 12, base_url: str = "", model: str = "",
         api_key: str = "", progress=None) -> dict:
    """Просит ИИ план и проверяет каждый мод через Modrinth."""
    prompt = (prompt or "").strip()
    if len(prompt) < 4:
        raise AIError("Опишите сборку хотя бы одним предложением")
    version = (version or "").strip()
    loader = instances.normalize_loader(loader)
    if not version:
        raise AIError("Не выбрана версия Minecraft")
    if loader == "vanilla":
        raise AIError("Для модов выберите Fabric, Quilt, Forge или NeoForge")
    count = max(4, min(int(count or 12), 30))

    def note(text: str) -> None:
        if progress:
            try:
                progress(text)
            except Exception:  # noqa: BLE001
                pass

    messages = [
        {"role": "system",
         "content": _system_prompt(version, loader, pc, count)},
        {"role": "user", "content": prompt},
    ]
    last_error = ""
    data = None
    for attempt in range(2):
        note("ИИ составляет план сборки…")
        try:
            answer = chat(base_url, model, api_key, messages)
            data = _json_from(answer)
            break
        except (AIError, ValueError) as exc:
            last_error = str(exc)
            if attempt == 0:
                messages.extend([
                    {"role": "assistant", "content": answer
                     if "answer" in locals() else ""},
                    {"role": "user",
                     "content": "Верни только валидный JSON-объект по схеме, "
                                "без markdown и пояснений."},
                ])
    if data is None:
        raise AIError(last_error or "ИИ не смог составить план")

    raw_mods = data.get("mods")
    if not isinstance(raw_mods, list) or not raw_mods:
        raise AIError("ИИ вернул план без списка модов")
    requested = []
    for item in raw_mods:
        if isinstance(item, str):
            item = {"name": item, "query": item}
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("query") or "").strip()
        query = str(item.get("query") or name).strip()
        if not name or not query:
            continue
        requested.append({
            "name": name[:80],
            "query": query[:80],
            "reason": str(item.get("reason") or "").strip()[:160],
        })
    if not requested:
        raise AIError("ИИ не вернул ни одного мода")

    items = []
    missing = []
    used: set = set()
    total = len(requested)
    for index, wanted in enumerate(requested, 1):
        note("Проверяю «%s» (%d/%d)…" % (wanted["name"], index, total))
        try:
            hits, _total_hits = modrinth.search(
                wanted["query"], version, loader, limit=8,
                sort="relevance")
        except Exception as exc:  # noqa: BLE001
            missing.append({"name": wanted["name"],
                            "reason": "поиск не удался: %s" % exc})
            continue
        hit = _best_hit(wanted["query"], hits, used)
        if hit is None:
            missing.append({"name": wanted["name"],
                            "reason": "не найден на Modrinth"})
            continue
        project_id = str(hit.get("project_id") or "")
        try:
            entries = modrinth.resolve(project_id, version, loader,
                                       root=hit, prefer_stable=True)
        except Exception as exc:  # noqa: BLE001
            missing.append({"name": wanted["name"],
                            "reason": str(exc)})
            continue
        if not entries:
            missing.append({"name": wanted["name"],
                            "reason": "нет совместимого файла"})
            continue
        used.add(project_id)
        root = entries[0]
        items.append({
            "title": str(hit.get("title") or root.get("title")
                         or wanted["name"]),
            "slug": str(hit.get("slug") or root.get("slug") or ""),
            "project_id": project_id,
            "reason": wanted["reason"],
            "version": str((root.get("version") or {}).get(
                "version_number") or ""),
            "downloads": int(hit.get("downloads") or 0),
            "plan": entries,
        })
    if not items:
        raise AIError("Не удалось найти совместимые моды. Попробуйте "
                      "другую версию, загрузчик или описание.")

    title = _clean_title(data.get("title"), "ИИ-сборка " + version)
    summary = re.sub(r"\s+", " ", str(data.get("summary") or "")).strip()
    return {
        "title": title,
        "summary": summary[:300],
        "version": version,
        "loader": loader,
        "pc": pc,
        "items": items,
        "missing": missing,
        "requested": requested,
    }


def merge_install(items: list) -> list:
    """Объединяет планы модов и их зависимостей без повторов."""
    merged = []
    seen = set()
    dependencies = []
    for item in items or []:
        for index, entry in enumerate(item.get("plan") or []):
            pid = str(entry.get("project_id") or "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            if index == 0:
                merged.append(entry)
            else:
                dependencies.append(entry)
    return merged + dependencies


def dependency_count(items: list) -> int:
    return max(0, len(merge_install(items)) - len(items or []))
