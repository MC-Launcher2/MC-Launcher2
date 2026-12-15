# -*- coding: utf-8 -*-
"""Разбор крашей Minecraft: crash-report, latest.log и коды выхода Java.

Только стандартная библиотека. Возвращает готовые для показа заголовок,
краткое описание, советы и подробности.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

CLASS_JAVA = {52: 8, 55: 11, 60: 16, 61: 17, 62: 18, 63: 19,
              64: 20, 65: 21, 66: 22, 67: 23, 68: 24, 69: 25}

# (регулярное выражение, заголовок, советы)
RULES = (
    (r"outofmemoryerror|java heap space|gc overhead limit",
     "Не хватает памяти",
     ("Увеличьте память (Xmx) в настройках лаунчера — например, до 4096 МБ.",
      "Закройте лишние программы и убедитесь, что Java 64-битная.")),
    (r"unsupportedclassversionerror|class file version",
     "Неподходящая версия Java",
     ("Выберите другую Java в настройках или нажмите «Скачать Java».",
      "Для новых версий Minecraft обычно нужна Java 21.")),
    (r"glfw error|pixel format not accelerated|opengl|wgl|"
     r"nvoglv|atio6axx|amdxc|failed to create window|"
     r"the driver does not appear to support opengl",
     "Проблема с графикой",
     ("Обновите драйвер видеокарты с сайта производителя.",
      "Уберите шейдеры/OptiFine или проверьте их версию.",
      "Попробуйте запустить без модов — так видно, виноват ли мод.")),
    (r"modresolutionexception|incompatible mod set|"
     r"missing or unsupported mandatory dependencies|"
     r"which is missing|duplicatemods|duplicate mods|"
     r"requires .* (?:of|version)|mod .* requires",
     "Конфликт или нехватка модов",
     ("Проверьте обязательные зависимости (например, Fabric API).",
      "Удалите дубликаты и моды, несовместимые с этой версией.")),
    (r"nosuchmethoderror|noclassdeffounderror|classnotfoundexception|"
     r"abstractmethoderror|incompatibleclasschangeerror|"
     r"verifyerror|linkageerror",
     "Несовместимый мод",
     ("Один из модов собран под другую версию Minecraft или Fabric.",
      "Обновите моды во вкладке «Установленные».")),
    (r"mixinapplyerror|invalidmixin|mixin.*(?:failed|error)",
     "Ошибка Mixin (мод)",
     ("Мод несовместим с версией игры или другим модом.",
      "Отключите недавно установленные моды и запустите снова.")),
    (r"accessdenied|permission denied|"
     r"the process cannot access the file|file is being used",
     "Нет доступа к файлам",
     ("Закройте игру и лаунчер, проверьте права на папку .minecraft.",
      "Антивирус или синхронизация папки могут блокировать файлы.")),
    (r"unable to access jarfile|could not find or load main class",
     "Не найден файл игры",
     ("Удалите папку versions с этой версией и запустите заново — "
      "файлы скачаются повторно.",
      "Проверьте, что диск не заполнен.")),
)

EXIT_CODES = {
    0xC0000005: ("Нарушение доступа к памяти",
                 ("Чаще всего это драйвер видеокарты, шейдеры или "
                  "конфликт модов.",
                  "Обновите драйвер GPU и попробуйте запуск без модов.")),
    0xC0000409: ("Аварийное завершение (stack buffer overrun)",
                 ("Проверьте драйверы и целостность файлов игры.",
                  "Отключите оверлеи (Discord, MSI Afterburner и т.п.).")),
    0xC0000135: ("Не найдена библиотека или Java",
                 ("Проверьте, что Java установлена и выбрана в настройках.",
                  "Переустановите Java 21.")),
    0xC000001D: ("Неверная инструкция процессора",
                 ("Java несовместима с процессором или повреждена.",
                  "Скачайте Java заново в настройках лаунчера.")),
}


def exit_hex(code: int) -> str:
    return "0x%08X" % (int(code) & 0xFFFFFFFF)


def _read(path: Path, limit: int = 60000) -> str:
    try:
        text = path.read_text("utf-8", errors="replace")
    except OSError:
        return ""
    return text[-limit:]


def latest_crash(game_dir: Path, since: float = 0.0) -> Optional[Path]:
    folder = Path(game_dir) / "crash-reports"
    if not folder.is_dir():
        return None
    reports = []
    try:
        for path in folder.glob("crash-*.txt"):
            if not path.is_file():
                continue
            try:
                if path.stat().st_mtime + 1 < since:
                    continue
            except OSError:
                continue
            reports.append(path)
    except OSError:
        return None
    if not reports:
        return None
    return max(reports, key=lambda item: item.stat().st_mtime)


def latest_log(game_dir: Path) -> Optional[Path]:
    path = Path(game_dir) / "logs" / "latest.log"
    return path if path.is_file() else None


def _description(text: str) -> str:
    match = re.search(r"^Description:\s*(.+)$", text, re.MULTILINE)
    if not match:
        return ""
    value = match.group(1).strip()
    return value


def _caused_by(text: str) -> str:
    for match in re.finditer(r"^Caused by:\s*(.+)$", text, re.MULTILINE):
        value = match.group(1).strip()
        if value and "java.lang" not in value[:20]:
            return value
    return ""


def _error_tail(log_text: str, lines: int = 45) -> str:
    rows = [row for row in log_text.splitlines() if row.strip()]
    if not rows:
        return ""
    picked = [row for row in rows if re.search(
        r"\b(ERROR|FATAL)\b|Exception|Error:|Caused by:", row)]
    if not picked:
        picked = rows[-15:]
    else:
        picked = picked[-lines:]
    return "\n".join(picked)


def analyze(game_dir: Path, exit_code: int = 0,
            since: float = 0.0) -> dict:
    """Собирает отчёт о завершении игры. found=False — краша не видно."""
    game_dir = Path(game_dir)
    report_path = latest_crash(game_dir, since)
    log_path = latest_log(game_dir)
    crash_text = _read(report_path) if report_path else ""
    log_text = _read(log_path, 160000) if log_path else ""
    combined = crash_text + "\n" + log_text
    lowered = combined.lower()

    title = ""
    advice: list = []
    for pattern, rule_title, rule_advice in RULES:
        if re.search(pattern, lowered):
            if not title:
                title = rule_title
            advice.extend(rule_advice)
            if len(advice) >= 4:
                break

    description = _description(crash_text)
    caused = _caused_by(crash_text)

    masked = int(exit_code) & 0xFFFFFFFF
    exit_info = EXIT_CODES.get(masked)
    if not title and exit_info:
        title = exit_info[0]
        advice.extend(exit_info[1])

    java_match = re.search(r"class file version (\d+)", crash_text)
    if java_match:
        needed = CLASS_JAVA.get(int(java_match.group(1)))
        if needed:
            advice.insert(0, "Мод собран под Java %d — выберите или скачайте её."
                          % needed)

    error_tail = _error_tail(log_text)
    found = bool(report_path or masked)

    if not title:
        if masked:
            title = "Игра завершилась с ошибкой"
        elif report_path:
            title = "Игра вылетела"
        else:
            title = "Краш не найден"

    if not advice:
        advice = ["Проверьте лог: первая строка с ERROR или Exception "
                  "обычно указывает на причину.",
                  "Попробуйте запустить без модов, чтобы исключить конфликт."]

    if crash_text:
        details = crash_text
    else:
        details = error_tail or log_text[-8000:]

    summary = description or caused or title
    if description and caused:
        summary = "%s\n%s" % (description, caused)

    return {
        "found": found,
        "title": title,
        "summary": summary,
        "advice": advice,
        "details": details.strip(),
        "crash_path": str(report_path) if report_path else "",
        "log_path": str(log_path) if log_path else "",
        "exit_code": exit_hex(exit_code),
        "exit_masked": masked,
        "checked_at": time.time(),
    }
