# -*- coding: utf-8 -*-
"""Кастомные виджеты: карточки, скруглённые кнопки, чипы, прогресс."""
from __future__ import annotations

import ctypes
import os
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from tkinter import ttk

THEMES = {
    "mc": {
        "label": "MC", "dark": True,
        "BG": "#0d0f10", "SIDEBAR": "#090b0c", "CARD": "#171a1c",
        "CARD_HOVER": "#1e2225", "CARD_SOFT": "#131618",
        "BORDER": "#282d2f", "FG": "#f1f4f2", "MUTED": "#98a29c",
        "ACCENT": "#3ddc5a", "ACCENT_HOVER": "#5cea76",
        "ON_ACCENT": "#061308", "SUCCESS": "#4ade80", "DANGER": "#ff6b74",
        "DISABLED_FILL": "#1c2a20", "DISABLED_FG": "#708077",
        "LOG_FG": "#cad8cf", "SUBTLE": "#75817a",
        "LAUNCH": "#45e065", "LAUNCH_HOVER": "#69f286", "ON_LAUNCH": "#041408",
        "HERO_PANEL": "#111815",
        "HERO_TOP": "#07110c", "HERO_BOTTOM": "#123b24",
        "HERO_HILL": "#0c2a19", "HERO_HILL2": "#071b10",
        "HERO_GROUND": "#103b20", "HERO_TREE": "#04120a",
        "HERO_MOON": "#e6ffe9",
    },
    "purple": {
        "label": "Фиолетовая", "dark": True,
        "BG": "#0d0914", "SIDEBAR": "#09060f", "CARD": "#171120",
        "CARD_HOVER": "#22182f", "CARD_SOFT": "#1e162a",
        "BORDER": "#2c203a", "FG": "#f3edff", "MUTED": "#9b8fb3",
        "ACCENT": "#8b5cf6", "ACCENT_HOVER": "#a78bfa",
        "ON_ACCENT": "#ffffff", "SUCCESS": "#5ee08a", "DANGER": "#ff6b81",
        "DISABLED_FILL": "#2a2138", "DISABLED_FG": "#7c7093",
        "LOG_FG": "#d8d0e8", "SUBTLE": "#86779b",
        "LAUNCH": "#7ce85a", "LAUNCH_HOVER": "#94f477", "ON_LAUNCH": "#08140a",
        "HERO_PANEL": "#161021",
        "HERO_TOP": "#19112d", "HERO_BOTTOM": "#2b1a47",
        "HERO_HILL": "#25163c", "HERO_HILL2": "#1b102e",
        "HERO_GROUND": "#16301f", "HERO_TREE": "#0d1d15",
        "HERO_MOON": "#f1e8ff",
    },
    "green_black": {
        "label": "Зелёно-чёрная", "dark": True,
        "BG": "#0b120e", "SIDEBAR": "#070d09", "CARD": "#141d17",
        "CARD_HOVER": "#1b2a20", "CARD_SOFT": "#18251d",
        "BORDER": "#26382c", "FG": "#eaf4ec", "MUTED": "#84a08d",
        "ACCENT": "#38c172", "ACCENT_HOVER": "#4fd986",
        "ON_ACCENT": "#06130b", "SUCCESS": "#4ade80", "DANGER": "#f87171",
        "DISABLED_FILL": "#243a2a", "DISABLED_FG": "#789583",
        "LOG_FG": "#c5d6c9", "SUBTLE": "#7b9784",
        "LAUNCH": "#7ce85a", "LAUNCH_HOVER": "#94f477", "ON_LAUNCH": "#06130b",
        "HERO_PANEL": "#101a13",
        "HERO_TOP": "#07140d", "HERO_BOTTOM": "#123524",
        "HERO_HILL": "#0e281b", "HERO_HILL2": "#081c12",
        "HERO_GROUND": "#143a22", "HERO_TREE": "#06150c",
        "HERO_MOON": "#dcffe6",
    },
    "green_white": {
        "label": "Зелёно-белая", "dark": False,
        "BG": "#f2f8f3", "SIDEBAR": "#e7f1ea", "CARD": "#ffffff",
        "CARD_HOVER": "#edf7f0", "CARD_SOFT": "#e8f3eb",
        "BORDER": "#d4e5da", "FG": "#142018", "MUTED": "#5c7566",
        "ACCENT": "#1f9d55", "ACCENT_HOVER": "#17864a",
        "ON_ACCENT": "#ffffff", "SUCCESS": "#1a7f37", "DANGER": "#d1242f",
        "DISABLED_FILL": "#dcece2", "DISABLED_FG": "#90a99a",
        "LOG_FG": "#22302a", "SUBTLE": "#5f776a",
        "LAUNCH": "#2fae5c", "LAUNCH_HOVER": "#249a4c", "ON_LAUNCH": "#ffffff",
        "HERO_PANEL": "#ffffff",
        "HERO_TOP": "#0a1f14", "HERO_BOTTOM": "#15402a",
        "HERO_HILL": "#12301f", "HERO_HILL2": "#0c2417",
        "HERO_GROUND": "#1d4a2d", "HERO_TREE": "#0a1c11",
        "HERO_MOON": "#e7fff0",
    },
    "black": {
        "label": "Чёрная", "dark": True,
        "BG": "#0f1115", "SIDEBAR": "#0b0d10", "CARD": "#171a21",
        "CARD_HOVER": "#1e2230", "CARD_SOFT": "#1c2029",
        "BORDER": "#262b36", "FG": "#eef1f5", "MUTED": "#8b94a5",
        "ACCENT": "#4f8cff", "ACCENT_HOVER": "#6ba0ff",
        "ON_ACCENT": "#ffffff", "SUCCESS": "#3fb950", "DANGER": "#f85149",
        "DISABLED_FILL": "#28324a", "DISABLED_FG": "#7d89a6",
        "LOG_FG": "#c9d1d9", "SUBTLE": "#737d92",
        "LAUNCH": "#5ee07a", "LAUNCH_HOVER": "#7cf294", "ON_LAUNCH": "#06140a",
        "HERO_PANEL": "#12151c",
        "HERO_TOP": "#0d1220", "HERO_BOTTOM": "#18253f",
        "HERO_HILL": "#141e33", "HERO_HILL2": "#0e1626",
        "HERO_GROUND": "#1b3324", "HERO_TREE": "#0b1a11",
        "HERO_MOON": "#eef3ff",
    },
    "white": {
        "label": "Белая", "dark": False,
        "BG": "#f4f6fa", "SIDEBAR": "#eaeef5", "CARD": "#ffffff",
        "CARD_HOVER": "#eef2f8", "CARD_SOFT": "#eff3f8",
        "BORDER": "#dde3ec", "FG": "#151a23", "MUTED": "#68718a",
        "ACCENT": "#2563eb", "ACCENT_HOVER": "#1d4ed8",
        "ON_ACCENT": "#ffffff", "SUCCESS": "#1a7f37", "DANGER": "#d1242f",
        "DISABLED_FILL": "#e3e8f0", "DISABLED_FG": "#98a2b3",
        "LOG_FG": "#24292f", "SUBTLE": "#677286",
        "LAUNCH": "#2f9e5a", "LAUNCH_HOVER": "#268a4d", "ON_LAUNCH": "#ffffff",
        "HERO_PANEL": "#ffffff",
        "HERO_TOP": "#101827", "HERO_BOTTOM": "#1d2d4d",
        "HERO_HILL": "#1a2742", "HERO_HILL2": "#131d33",
        "HERO_GROUND": "#1e3a2a", "HERO_TREE": "#0c1c12",
        "HERO_MOON": "#f2f6ff",
    },
}
DEFAULT_THEME = "mc"
COLOR_KEYS = ("BG", "SIDEBAR", "CARD", "CARD_HOVER", "CARD_SOFT",
              "BORDER", "FG", "MUTED", "ACCENT", "ACCENT_HOVER",
              "ON_ACCENT", "SUCCESS", "DANGER", "DISABLED_FILL",
              "DISABLED_FG", "LOG_FG", "SUBTLE", "LAUNCH", "LAUNCH_HOVER",
              "ON_LAUNCH", "HERO_PANEL", "HERO_TOP", "HERO_BOTTOM",
              "HERO_HILL", "HERO_HILL2", "HERO_GROUND", "HERO_TREE",
              "HERO_MOON")
CURRENT_THEME = DEFAULT_THEME
IS_DARK = True
FONT = "Segoe UI"


def set_theme(name: str) -> str:
    """Переключает палитру; виджеты читают цвета при создании."""
    global CURRENT_THEME, IS_DARK
    if name == "millida":  # старое имя темы в config.json
        name = "mc"
    palette = THEMES.get(name) or THEMES[DEFAULT_THEME]
    CURRENT_THEME = name if name in THEMES else DEFAULT_THEME
    IS_DARK = bool(palette.get("dark", True))
    for key in COLOR_KEYS:
        globals()[key] = palette[key]
    return CURRENT_THEME


set_theme(DEFAULT_THEME)


ICON_FONT = "Segoe UI Symbol"


def font(size=10, weight="normal"):
    return (FONT, size, weight)


def icon_font(size=16):
    return (ICON_FONT, size)


def mix(color_a: str, color_b: str, amount: float) -> str:
    """Смешивает два цвета #rrggbb; amount=0 → color_a, 1 → color_b."""
    amount = max(0.0, min(1.0, float(amount)))
    try:
        a = [int(color_a[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(color_b[i:i + 2], 16) for i in (1, 3, 5)]
    except (ValueError, IndexError):
        return color_a
    return "#%02x%02x%02x" % tuple(
        int(a[i] + (b[i] - a[i]) * amount) for i in range(3))


def round_rect(canvas: tk.Canvas, x1, y1, x2, y2, r, **kwargs):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    points = (
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    )
    return canvas.create_polygon(points, smooth=True, **kwargs)


def dark_titlebar(window) -> None:
    """Тёмный заголовок окна Windows 10/11 (не критично, если не выйдет)."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        enabled = ctypes.c_int(1 if IS_DARK else 0)
        for attribute in (20, 19):  # 20 — Win10 2004+, 19 — старее
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(enabled), ctypes.sizeof(enabled))
            if result == 0:
                break
        # Без принудительной перерисовки неклиентской области Windows 10
        # иногда оставляет заголовок белым с белыми кнопками — их не видно.
        user32 = ctypes.windll.user32
        user32.SendMessageW(hwnd, 0x0086, 0, 0)  # WM_NCACTIVATE
        user32.SendMessageW(hwnd, 0x0086, 1, 0)
        ctypes.windll.dwmapi.DwmFlush()
    except Exception:  # noqa: BLE001 - оформление не должно ломать окно
        pass


class Card(tk.Canvas):
    """Прямоугольник со скруглёнными углами и внутренним фреймом .body."""

    def __init__(self, master, *, height=140, padding=18, fill=None,
                 outline=None, radius=18, bg=None, **kwargs):
        fill = CARD if fill is None else fill
        outline = BORDER if outline is None else outline
        bg = BG if bg is None else bg
        super().__init__(master, height=height, bg=bg, highlightthickness=0,
                         bd=0, **kwargs)
        self._fill = fill
        self._outline = outline
        self._radius = radius
        self._padding = padding
        self.body = tk.Frame(self, bg=fill)
        self._win = self.create_window(padding, padding, window=self.body,
                                       anchor="nw")
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, event):
        self.delete("card_shape")
        round_rect(self, 1, 1, event.width - 2, event.height - 2,
                   self._radius, fill=self._fill, outline=self._outline,
                   tags="card_shape")
        self.tag_lower("card_shape")
        self.itemconfigure(self._win,
                           width=max(1, event.width - 2 * self._padding),
                           height=max(1, event.height - 2 * self._padding))

    def fit_height(self) -> None:
        """Подгоняет высоту карточки под её содержимое."""
        self.update_idletasks()
        self.configure(height=self.body.winfo_reqheight() + 2 * self._padding)


class RoundedButton(tk.Canvas):
    def __init__(self, master, text="", command=None, height=52, radius=14,
                 fill=None, hover=None, fg=None,
                 font_=font(11, "bold"), bg=None, disabled_fill=None,
                 disabled_fg=None, **kwargs):
        fill = ACCENT if fill is None else fill
        hover = ACCENT_HOVER if hover is None else hover
        fg = ON_ACCENT if fg is None else fg
        bg = CARD if bg is None else bg
        disabled_fill = DISABLED_FILL if disabled_fill is None else disabled_fill
        disabled_fg = DISABLED_FG if disabled_fg is None else disabled_fg
        super().__init__(master, height=height, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2", **kwargs)
        self._command = command
        self._text = text
        self._radius = radius
        self._fill = fill
        self._hover = hover
        self._fg = fg
        self._font = font_
        self._disabled_fill = disabled_fill
        self._disabled_fg = disabled_fg
        self._enabled = True
        self._hovered = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _draw(self):
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1:
            return
        self.delete("all")
        fill = self._fill if self._enabled else self._disabled_fill
        if self._hovered and self._enabled:
            fill = self._hover
        round_rect(self, 1, 1, width - 2, height - 2, self._radius,
                   fill=fill, outline="")
        self.create_text(width / 2, height / 2, text=self._text,
                         fill=self._fg if self._enabled else self._disabled_fg,
                         font=self._font)

    def _on_enter(self, _event):
        self._hovered = True
        self._draw()

    def _on_leave(self, _event):
        self._hovered = False
        self._draw()

    def _on_click(self, _event):
        if self._enabled and self._command:
            self._command()

    def set_text(self, text: str) -> None:
        self._text = text
        self._draw()

    def set_command(self, command) -> None:
        self._command = command

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


class Pill(tk.Canvas):
    """Переключатель-чип (Fabric, снапшоты)."""

    def __init__(self, master, text, variable, command=None, bg=None,
                 fill=None, active_fill=None, **kwargs):
        fnt = tkfont.Font(font=font(9))
        width = fnt.measure(text) + 30
        bg = CARD if bg is None else bg
        fill = CARD_SOFT if fill is None else fill
        active_fill = ACCENT if active_fill is None else active_fill
        super().__init__(master, width=width, height=28, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2", **kwargs)
        self._text = text
        self._var = variable
        self._command = command
        self._bg = bg
        self._fill = fill
        self._active_fill = active_fill
        self.bind("<Button-1>", self._toggle)
        self.bind("<Configure>", lambda _e: self._draw())
        try:
            variable.trace_add("write", lambda *_: self._draw())
        except AttributeError:  # старые версии Tk
            variable.trace("w", lambda *_: self._draw())

    def _toggle(self, _event=None):
        self._var.set(not bool(self._var.get()))
        if self._command:
            self._command()

    def _draw(self):
        try:
            width = self.winfo_width()
        except tk.TclError:  # виджет уже уничтожен при смене темы
            return
        height = self.winfo_height()
        if width <= 1:
            return
        active = bool(self._var.get())
        self.delete("all")
        round_rect(self, 1, 1, width - 2, height - 2, (height - 2) / 2,
                   fill=self._active_fill if active else self._fill,
                   outline="")
        self.create_text(width / 2, height / 2, text=self._text,
                         fill=ON_ACCENT if active else MUTED, font=font(9))


class Slider(tk.Canvas):
    """Горизонтальный слайдер со скруглённым треком."""

    def __init__(self, master, *, from_=1024, to=16384, step=128,
                 variable=None, command=None, height=30, bg=None,
                 track=None, fill=None, **kwargs):
        bg = CARD if bg is None else bg
        track = CARD_SOFT if track is None else track
        fill = ACCENT if fill is None else fill
        super().__init__(master, height=height, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2", **kwargs)
        self._min = float(from_)
        self._max = float(to)
        self._step = float(step)
        self._var = variable if variable is not None else tk.DoubleVar(value=from_)
        self._command = command
        self._track = track
        self._fill = fill
        self._pad = 10
        self._show_value = True
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        try:
            self._var.trace_add("write", lambda *_: self._draw())
        except AttributeError:
            self._var.trace("w", lambda *_: self._draw())

    def _fraction(self) -> float:
        span = self._max - self._min
        if span <= 0:
            return 0.0
        try:
            value = float(self._var.get())
        except (ValueError, tk.TclError):
            value = self._min
        return max(0.0, min(1.0, (value - self._min) / span))

    def _draw(self) -> None:
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1:
            return
        self.delete("all")
        cy = height / 2
        x1 = self._pad
        x2 = width - self._pad
        round_rect(self, x1, cy - 3, x2, cy + 3, 3, fill=self._track,
                   outline="")
        fx = x1 + (x2 - x1) * self._fraction()
        round_rect(self, x1, cy - 3, max(x1 + 8, fx), cy + 3, 3,
                   fill=self._fill, outline="")
        radius = 8
        self.create_oval(fx - radius, cy - radius, fx + radius, cy + radius,
                         fill=self._fill, outline=ON_ACCENT, width=2)

    def _set_from_x(self, x: int) -> None:
        width = self.winfo_width()
        x1 = self._pad
        x2 = width - self._pad
        if x2 <= x1:
            return
        fraction = max(0.0, min(1.0, (x - x1) / float(x2 - x1)))
        value = self._min + fraction * (self._max - self._min)
        value = round(value / self._step) * self._step
        value = max(self._min, min(self._max, value))
        if abs(float(self._var.get()) - value) >= 0.5:
            self._var.set(value)
            if self._command:
                self._command(value)
        self._draw()

    def _on_press(self, event):
        self._set_from_x(event.x)

    def _on_drag(self, event):
        self._set_from_x(event.x)


class Progress(tk.Canvas):
    def __init__(self, master, *, height=6, bg=None, track=None,
                 fill=None, **kwargs):
        bg = CARD if bg is None else bg
        track = CARD_SOFT if track is None else track
        fill = ACCENT if fill is None else fill
        super().__init__(master, height=height, bg=bg, highlightthickness=0,
                         bd=0, **kwargs)
        self._track = track
        self._fill = fill
        self._value = 0.0
        self.bind("<Configure>", lambda _e: self._draw())

    def set(self, fraction: float) -> None:
        self._value = max(0.0, min(1.0, float(fraction)))
        self._draw()

    def _draw(self):
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1:
            return
        self.delete("all")
        radius = height / 2
        round_rect(self, 0, 0, width, height, radius, fill=self._track,
                   outline="")
        if self._value > 0:
            end = max(height, width * self._value)
            round_rect(self, 0, 0, end, height, radius, fill=self._fill,
                       outline="")


class SideButton(tk.Frame):
    def __init__(self, master, text, command=None, bg=None):
        bg = SIDEBAR if bg is None else bg
        super().__init__(master, bg=bg, cursor="hand2")
        self._bg = bg
        self._command = command
        self._active = False
        self.bar = tk.Frame(self, width=3, bg=bg)
        self.bar.pack(side="left", fill="y")
        self.label = tk.Label(self, text="   " + text, bg=bg, fg=MUTED,
                              anchor="w", font=font(10), padx=12, pady=9)
        self.label.pack(side="left", fill="x", expand=True)
        for widget in (self, self.bar, self.label):
            widget.bind("<Button-1>", self._click)
        self.label.bind("<Enter>", self._enter)
        self.label.bind("<Leave>", self._leave)
        self.bar.bind("<Enter>", self._enter)
        self.bar.bind("<Leave>", self._leave)

    def _click(self, _event=None):
        if self._command:
            self._command()

    def _enter(self, _event=None):
        if not self._active:
            self.label.configure(bg=CARD_HOVER)

    def _leave(self, _event=None):
        if not self._active:
            self.label.configure(bg=self._bg)

    def set_active(self, active: bool) -> None:
        self._active = active
        self.bar.configure(bg=ACCENT if active else self._bg)
        self.label.configure(bg=CARD if active else self._bg,
                             fg=FG if active else MUTED,
                             font=font(10, "bold") if active else font(10))


class NavButton(tk.Canvas):
    """Пункт бокового меню в стиле MC: значок в квадрате и подпись."""

    def __init__(self, master, glyph, label, command=None, bg=None,
                 height=42):
        bg = SIDEBAR if bg is None else bg
        super().__init__(master, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._glyph = glyph
        self._label = label
        self._command = command
        self._bg = bg
        self._active = False
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _draw(self) -> None:
        try:
            width = self.winfo_width()
            height = self.winfo_height()
        except tk.TclError:
            return
        if width <= 1:
            return
        self.delete("all")
        if self._active:
            fill = mix(CARD, ACCENT, 0.16)
        elif self._hover:
            fill = CARD_HOVER
        else:
            fill = self._bg
        round_rect(self, 1, 1, width - 1, height - 1, 10, fill=fill,
                   outline="")
        if self._active:
            round_rect(self, 3, 9, 7, height - 9, 2, fill=ACCENT,
                       outline="")
        box = 24
        x1 = 14 if self._active else 12
        y1 = (height - box) / 2
        icon_fill = ACCENT if self._active else CARD_SOFT
        round_rect(self, x1, y1, x1 + box, y1 + box, 7, fill=icon_fill,
                   outline="")
        self.create_text(x1 + box / 2, y1 + box / 2, text=self._glyph,
                         fill=ON_ACCENT if self._active else MUTED,
                         font=icon_font(11))
        self.create_text(x1 + box + 11, height / 2, text=self._label,
                         anchor="w", fill=FG if self._active else MUTED,
                         font=font(9, "bold" if self._active else "normal"))

    def _click(self, _event=None) -> None:
        if self._command:
            self._command()

    def _enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self._draw()


class SourceTile(tk.Frame):
    """Пункт боковой панели источников: цветной значок и подпись."""

    def __init__(self, master, glyph, label, command=None,
                 accent="#8b5cf6", bg=None):
        bg = BG if bg is None else bg
        super().__init__(master, bg=bg, cursor="hand2", width=132,
                         height=48)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._bg = bg
        self._glyph = glyph
        self._accent = accent
        self._command = command
        self._active = False
        self._hover = False
        self._bar = tk.Frame(self, width=3, bg=bg)
        self._bar.pack(side="left", fill="y")
        self._logo = tk.Canvas(self, width=26, height=26, bg=bg,
                               highlightthickness=0, bd=0)
        self._logo.pack(side="left", padx=(9, 7))
        self._text = tk.Label(self, text=label, bg=bg, fg=MUTED,
                              font=font(9), anchor="w")
        self._text.pack(side="left", fill="x", expand=True, padx=(0, 6))
        for widget in (self, self._bar, self._logo, self._text):
            widget.bind("<Button-1>", self._click)
            widget.bind("<Enter>", self._enter)
            widget.bind("<Leave>", self._leave)

    def _draw(self) -> None:
        bg = CARD if self._active else (
            CARD_HOVER if self._hover else self._bg)
        self.configure(bg=bg)
        self._bar.configure(bg=self._accent if self._active else bg)
        self._logo.configure(bg=bg)
        self._logo.delete("all")
        self._logo.create_oval(1, 1, 25, 25, fill=self._accent, outline="")
        self._logo.create_text(13, 13, text=self._glyph, fill="#ffffff",
                               font=font(10, "bold"))
        self._text.configure(
            bg=bg, fg=FG if self._active else MUTED,
            font=font(9, "bold" if self._active else "normal"))

    def _click(self, _event=None) -> None:
        if self._command:
            self._command()

    def _enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self._draw()


class RailButton(tk.Canvas):
    """Кнопка вертикальной панели: иконка в круге и подпись."""

    def __init__(self, master, glyph, label, command=None, bg=None,
                 active=False):
        bg = SIDEBAR if bg is None else bg
        super().__init__(master, width=64, height=54, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._glyph = glyph
        self._label = label
        self._command = command
        self._active = active
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def _draw(self):
        self.delete("all")
        width = self.winfo_width() or 64
        height = self.winfo_height() or 54
        cx = width / 2
        radius = 17
        cy = 19
        if self._active:
            self.create_oval(cx - radius, cy - radius, cx + radius,
                             cy + radius, fill=ACCENT, outline="")
            glyph_fill, label_fill, weight = ON_ACCENT, ACCENT, "bold"
        else:
            if self._hover:
                self.create_oval(cx - radius, cy - radius, cx + radius,
                                 cy + radius, fill=CARD_HOVER, outline="")
            glyph_fill, label_fill, weight = MUTED, SUBTLE, "normal"
        if self._glyph == "▶":
            # у символа «▶» визуальный центр ниже — рисуем треугольник сами
            self.create_polygon(cx - 4, cy - 7, cx - 4, cy + 7, cx + 7, cy,
                                fill=glyph_fill, outline="")
        else:
            self.create_text(cx, cy, text=self._glyph, fill=glyph_fill,
                             font=icon_font(15))
        self.create_text(cx, height - 10, text=self._label,
                         fill=label_fill, font=font(7, weight))

    def _click(self, _event=None):
        if self._command:
            self._command()

    def _enter(self, _event=None):
        self._hover = True
        self._draw()

    def _leave(self, _event=None):
        self._hover = False
        self._draw()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._draw()


class HeroBanner(tk.Canvas):
    """Большая карточка-баннер с пиксельным ночным пейзажем."""

    def __init__(self, master, *, height=330, bg=None):
        bg = BG if bg is None else bg
        super().__init__(master, height=height, bg=bg,
                         highlightthickness=0, bd=0)
        self._badge = ""
        self._title = ""
        self._desc = ""
        self.bind("<Configure>", lambda _e: self._draw())

    def set_content(self, badge: str, title: str, desc: str) -> None:
        badge, title, desc = badge or "", title or "", desc or ""
        if (badge, title, desc) == (self._badge, self._title, self._desc):
            return
        self._badge = badge
        self._title = title
        self._desc = desc
        self._draw()

    def _draw(self) -> None:
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1 or height <= 1:
            return
        self.delete("all")

        # небо
        top = mix(HERO_TOP, HERO_BOTTOM, 0.12)
        bottom = mix(HERO_TOP, HERO_BOTTOM, 1.0)
        for y in range(0, height, 2):
            color = mix(top, bottom, y / float(height))
            self.create_line(0, y, width, y, fill=color, width=2,
                             tags="art")

        # звёзды
        for index in range(34):
            x = int((index * 137 + 31) % max(1, width))
            y = int((index * 67 + 19) % max(1, int(height * 0.58)))
            size = 2 if index % 7 == 0 else 1
            self.create_rectangle(x, y, x + size, y + size,
                                  fill=HERO_MOON, outline="", tags="art")

        # луна
        moon_x = width * 0.82
        moon_y = height * 0.19
        moon_r = max(18, min(44, width * 0.07, height * 0.12))
        self.create_oval(moon_x - moon_r, moon_y - moon_r,
                         moon_x + moon_r, moon_y + moon_r,
                         fill=HERO_MOON, outline="", tags="art")
        shift = moon_r * 0.42
        cut_y = mix(top, bottom, moon_y / float(height))
        self.create_oval(moon_x - moon_r + shift, moon_y - moon_r - shift,
                         moon_x + moon_r + shift, moon_y + moon_r - shift,
                         fill=cut_y, outline="", tags="art")

        # дальние и ближние холмы
        self.create_polygon(
            0, height, 0, height * 0.63,
            width * 0.14, height * 0.53, width * 0.28, height * 0.62,
            width * 0.45, height * 0.48, width * 0.63, height * 0.62,
            width * 0.78, height * 0.54, width, height * 0.60,
            width, height, fill=HERO_HILL2, outline="", tags="art")
        self.create_polygon(
            0, height, 0, height * 0.78,
            width * 0.18, height * 0.68, width * 0.36, height * 0.77,
            width * 0.55, height * 0.66, width * 0.72, height * 0.75,
            width * 0.88, height * 0.69, width, height * 0.74,
            width, height, fill=HERO_HILL, outline="", tags="art")

        # земля
        ground_y = height * 0.78
        self.create_rectangle(0, ground_y, width, height,
                              fill=HERO_GROUND, outline="", tags="art")
        edge = mix(HERO_GROUND, HERO_TREE, 0.55)
        for x in range(0, width, 34):
            self.create_rectangle(x, ground_y, x + 22,
                                  ground_y + 6, fill=edge, outline="",
                                  tags="art")

        # пиксельные деревья
        for ratio, scale in ((0.60, 1.0), (0.70, 0.75), (0.90, 0.85)):
            self._tree(width * ratio, ground_y, scale * height / 330.0)

        # бейдж
        badge_font = tkfont.Font(font=font(8, "bold"))
        badge_width = badge_font.measure(self._badge) + 22
        round_rect(self, 26, 24, 26 + badge_width, 46, 11, fill=ACCENT,
                   outline="", tags="text")
        self.create_text(26 + badge_width / 2, 35, text=self._badge,
                         fill=ON_ACCENT, font=font(8, "bold"), tags="text")

        # заголовок и описание
        title_size = 24 if height >= 280 else 19
        self.create_text(28, 62, text=self._title, anchor="nw",
                         fill=mix(HERO_BOTTOM, "#000000", 0.55),
                         font=font(title_size, "bold"), tags="text")
        self.create_text(27, 60, text=self._title, anchor="nw",
                         fill="#ffffff", font=font(title_size, "bold"),
                         tags="text")
        self.create_text(29, 100, text=self._desc, anchor="nw",
                         fill=mix(FG, HERO_BOTTOM, 0.12), justify="left",
                         width=max(220, min(width - 58, 540)),
                         font=font(9), tags="text")

    def _tree(self, x: float, base_y: float, scale: float) -> None:
        trunk_w = max(4, int(7 * scale))
        trunk_h = max(14, int(38 * scale))
        self.create_rectangle(x - trunk_w / 2, base_y - trunk_h,
                              x + trunk_w / 2, base_y,
                              fill=HERO_TREE, outline="", tags="art")
        leaf = mix(HERO_TREE, HERO_GROUND, 0.38)
        unit = max(4, int(8 * scale))
        for dx, dy, w, h in ((-2, -0.2, 5, 2), (-1, -1.6, 4, 2),
                             (0, -3.0, 3.4, 2), (-2.5, -3.0, 2.2, 2),
                             (1.2, -3.0, 2.2, 2), (-1.5, -4.4, 2.6, 2)):
            self.create_rectangle(
                x + dx * unit, base_y - trunk_h + dy * unit,
                x + (dx + w) * unit, base_y - trunk_h + (dy + h) * unit,
                fill=leaf, outline="", tags="art")


class BannerCard(tk.Canvas):
    """Прямоугольная карточка-баннер в нижнем ряду главного экрана."""

    def __init__(self, master, *, tag, title, subtitle="", glyph="",
                 accent=None, command=None, height=146, bg=None):
        bg = BG if bg is None else bg
        accent = ACCENT if accent is None else accent
        super().__init__(master, width=160, height=height, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._tag = tag
        self._title = title
        self._subtitle = subtitle
        self._glyph = glyph
        self._accent = accent
        self._command = command
        self._hover = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)

    def set_subtitle(self, subtitle: str) -> None:
        subtitle = subtitle or ""
        if subtitle == self._subtitle:
            return
        self._subtitle = subtitle
        self._draw()

    def _draw(self):
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 1 or height <= 1:
            return
        self.delete("all")
        fill = mix(CARD, self._accent, 0.10)
        outline = self._accent if self._hover else BORDER
        round_rect(self, 1, 1, width - 2, height - 2, 16, fill=fill,
                   outline=outline)

        title_size = 10 if width >= 230 else (9 if width >= 200 else 8)
        text_width = max(80, width - 64)
        title_font = font(title_size, "bold")
        if tkfont.Font(font=title_font).measure(self._title) > text_width:
            title_size = max(7, title_size - 1)
            title_font = font(title_size, "bold")

        if self._glyph and width >= 200:
            r = 16
            cx, cy = width - 29, 29
            self.create_oval(cx - r, cy - r, cx + r, cy + r,
                             fill=self._accent, outline="")
            self.create_text(cx, cy - 1, text=self._glyph,
                             fill=ON_ACCENT, font=icon_font(15))

        self.create_text(18, 14, text=self._tag, anchor="nw",
                         fill=self._accent, font=font(7, "bold"))
        self.create_text(18, 32, text=self._title, anchor="nw",
                         fill=FG, font=title_font, width=text_width)
        self.create_text(18, 55, text=self._subtitle, anchor="nw",
                         fill=MUTED, font=font(7 if width < 200 else 8),
                         justify="left",
                         width=max(100, width - 36))

        r = 13
        cx, cy = width - 24, height - 24
        self.create_oval(cx - r, cy - r, cx + r, cy + r,
                         fill=self._accent, outline="")
        self.create_text(cx, cy - 1, text="→", fill=ON_ACCENT,
                         font=font(10, "bold"))

    def _click(self, _event=None):
        if self._command:
            self._command()

    def _enter(self, _event=None):
        self._hover = True
        self._draw()

    def _leave(self, _event=None):
        self._hover = False
        self._draw()


class Avatar(tk.Canvas):
    def __init__(self, master, letter="P", size=36, bg=None, fill=None,
                 **kwargs):
        bg = BG if bg is None else bg
        fill = ACCENT if fill is None else fill
        super().__init__(master, width=size, height=size, bg=bg,
                         highlightthickness=0, bd=0, **kwargs)
        self._size = size
        self._letter = letter
        self._fill = fill
        self._photo = None
        self._image = None
        self.bind("<Configure>", lambda _e: self._draw())

    def set_letter(self, letter: str) -> None:
        self._letter = letter
        self._image = None
        self._draw()

    def set_image(self, photo) -> None:
        """Показывает готовую картинку (например, лицо скина) вместо буквы."""
        self._image = photo
        self._draw()

    def clear_image(self) -> None:
        self._image = None
        self._draw()

    def _draw(self):
        self.delete("all")
        size = self._size
        letter = (self._letter or "?").upper()[:1]
        if self._image is not None:
            self._photo = self._image
            self.create_image(0, 0, image=self._photo, anchor="nw")
            return
        try:
            photo = _avatar_photo(size, self._fill, letter)
        except Exception:  # noqa: BLE001 — Pillow не обязателен
            photo = None
        if photo is not None:
            self._photo = photo
            self.create_image(0, 0, image=photo, anchor="nw")
            return
        self._photo = None
        self.create_oval(0, 0, size - 1, size - 1, fill=self._fill, outline="")
        self.create_text(size / 2, size / 2 + 1,
                         text=letter,
                         fill=ON_ACCENT,
                         font=(FONT, int(size / 2.6), "bold"))


def _avatar_photo(size: int, fill: str, letter: str):
    """Сглаженный круглый аватар, отрисованный с суперсэмплингом."""
    from PIL import Image, ImageDraw, ImageFont, ImageTk

    scale = 4
    side = max(8, int(size) * scale)
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, side - 1, side - 1), fill=fill)

    font = None
    font_size = max(6, int(side / 2.6))
    for name in ("segoeuib.ttf", "arialbd.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(name, font_size)
            break
        except OSError:
            continue
    if font is None:
        font = ImageFont.load_default()
    draw.text((side / 2, side / 2), letter, font=font, fill=ON_ACCENT,
              anchor="mm")

    image = image.resize((int(size), int(size)), Image.LANCZOS)
    return ImageTk.PhotoImage(image)

class LoginDialog(tk.Toplevel):
    """Тёмное модальное окно входа в Ely.by."""

    def __init__(self, master, submit, bg=None, on_microsoft=None):
        bg = BG if bg is None else bg
        super().__init__(master)
        self._submit_cb = submit
        self._on_microsoft = on_microsoft
        self._busy = False
        self._two_factor = False
        self.title("Вход в аккаунт")
        self.configure(bg=bg)
        self.resizable(False, False)
        self.transient(master)

        pad = tk.Frame(self, bg=bg, padx=26, pady=22)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="ELY.BY", bg=bg, fg=ACCENT,
                 font=font(8, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="Вход в аккаунт", bg=bg, fg=FG,
                 font=font(16, "bold")).grid(row=1, column=0, sticky="w",
                                             pady=(2, 0))
        tk.Label(pad, text="E-mail или ник и пароль от account.ely.by", bg=bg,
                 fg=MUTED, font=font(9)).grid(row=2, column=0, sticky="w",
                                              pady=(3, 16))

        self.user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        self.code_var = tk.StringVar()

        def field(label, row, variable, show=""):
            tk.Label(pad, text=label, bg=bg, fg=MUTED,
                     font=font(9)).grid(row=row, column=0, sticky="w")
            entry = ttk.Entry(pad, textvariable=variable, show=show,
                              font=font(10))
            entry.grid(row=row + 1, column=0, sticky="ew", pady=(4, 12),
                       ipady=3)
            entry.bind("<Return>", lambda _e: self._submit())
            return entry

        self.user_entry = field("Логин", 3, self.user_var)
        self.pass_entry = field("Пароль", 5, self.pass_var, show="*")

        self.code_label = tk.Label(pad, text="Код 2FA", bg=bg, fg=MUTED,
                                   font=font(9))
        self.code_entry = ttk.Entry(pad, textvariable=self.code_var,
                                    font=font(10))
        self.code_entry.bind("<Return>", lambda _e: self._submit())
        self.code_label.grid(row=7, column=0, sticky="w")
        self.code_entry.grid(row=8, column=0, sticky="ew", pady=(4, 12),
                             ipady=3)
        self.code_label.grid_remove()
        self.code_entry.grid_remove()

        self.error_var = tk.StringVar(value="")
        self.error_label = tk.Label(pad, textvariable=self.error_var, bg=bg,
                                    fg=DANGER, font=font(9), wraplength=330,
                                    justify="left")
        self.error_label.grid(row=9, column=0, sticky="w", pady=(0, 10))

        self.submit_btn = RoundedButton(pad, text="Войти", height=44,
                                        command=self._submit, bg=bg)
        self.submit_btn.grid(row=10, column=0, sticky="ew")

        note_row = 11
        if on_microsoft is not None:
            tk.Label(pad, text="или", bg=bg, fg=SUBTLE,
                     font=font(8)).grid(row=11, column=0, pady=(8, 4))
            self.ms_btn = RoundedButton(
                pad, text="Войти через Microsoft", height=40,
                fill=CARD_SOFT, hover=CARD_HOVER, fg=FG, bg=bg,
                font_=font(9, "bold"), command=self._microsoft)
            self.ms_btn.grid(row=12, column=0, sticky="ew")
            note_row = 13

        tk.Label(pad, text="Пароль не сохраняется — только токен сессии, "
                          "зашифрованный в Windows.", bg=bg, fg=SUBTLE,
                 font=font(8), wraplength=330, justify="left").grid(
            row=note_row, column=0, sticky="w", pady=(12, 0))

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: None if self._busy else self.close())

        try:
            icon = master.iconbitmap()
            if icon:
                self.iconbitmap(icon)
        except tk.TclError:
            pass
        self._fit()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after(120, self.user_entry.focus_set)

    def _fit(self) -> None:
        """Подгоняет размер и центрирует окно (в т.ч. после появления 2FA)."""
        self.update_idletasks()
        width = max(380, self.winfo_reqwidth())
        height = self.winfo_reqheight()
        master = self.master
        try:
            x = master.winfo_rootx() + (master.winfo_width() - width) // 2
            y = master.winfo_rooty() + (master.winfo_height() - height) // 2
        except tk.TclError:
            x = y = 200
        self.geometry("%dx%d+%d+%d" % (width, height, max(0, x), max(0, y)))
        dark_titlebar(self)

    # -- внешнее управление --------------------------------------------------
    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.submit_btn.set_enabled(not busy)
        self.submit_btn.set_text("Вход…" if busy else "Войти")
        for entry in (self.user_entry, self.pass_entry, self.code_entry):
            entry.configure(state="disabled" if busy else "normal")

    def show_error(self, text: str) -> None:
        self.error_var.set(text)
        self._fit()

    def require_2fa(self) -> None:
        self._two_factor = True
        self.show_error("Аккаунт защищён 2FA — введите код из приложения.")
        self.code_label.grid()
        self.code_entry.grid()
        self.code_var.set("")
        self._fit()
        self.code_entry.focus_set()

    def close(self) -> None:
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    # -- отправка -------------------------------------------------------------
    def _submit(self) -> None:
        if self._busy:
            return
        user = self.user_var.get().strip()
        password = self.pass_var.get()
        if not user or not password:
            self.show_error("Введите логин и пароль.")
            return
        self.error_var.set("")
        self.set_busy(True)
        self._submit_cb(user, password, self.code_var.get().strip())

    def _microsoft(self) -> None:
        if self._busy or self._on_microsoft is None:
            return
        self._on_microsoft()


class MicrosoftLoginDialog(tk.Toplevel):
    """Вход через Microsoft по коду устройства (client_id из Azure)."""

    def __init__(self, master, on_start, on_cancel, initial_client_id="",
                 bg=None):
        bg = BG if bg is None else bg
        super().__init__(master)
        self._on_start = on_start
        self._on_cancel = on_cancel
        self._busy = False
        self._code = ""
        self._uri = "https://microsoft.com/link"
        self.title("Вход через Microsoft")
        self.configure(bg=bg)
        self.resizable(False, False)
        self.transient(master)

        pad = tk.Frame(self, bg=bg, padx=26, pady=22)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="MICROSOFT", bg=bg, fg=ACCENT,
                 font=font(8, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="Вход через Microsoft", bg=bg, fg=FG,
                 font=font(16, "bold")).grid(row=1, column=0, sticky="w",
                                             pady=(2, 0))
        tk.Label(pad, text="Код подтверждения на сайте Microsoft — пароль "
                          "в лаунчер не попадает.", bg=bg, fg=MUTED,
                 font=font(9), wraplength=360, justify="left").grid(
            row=2, column=0, sticky="w", pady=(3, 14))

        self.client_var = tk.StringVar(value=initial_client_id or "")
        tk.Label(pad, text="ID приложения Azure (client_id)", bg=bg,
                 fg=MUTED, font=font(9)).grid(row=3, column=0, sticky="w")
        self.client_entry = ttk.Entry(pad, textvariable=self.client_var,
                                      font=font(10))
        self.client_entry.grid(row=4, column=0, sticky="ew", pady=(4, 4),
                               ipady=3)
        self.client_entry.bind("<Return>", lambda _e: self._start())
        tk.Label(pad, text="Публичное приложение Azure с включённым потоком "
                          "устройства; сохраняется в config.json.",
                 bg=bg, fg=SUBTLE, font=font(8), wraplength=360,
                 justify="left").grid(row=5, column=0, sticky="w",
                                      pady=(0, 12))

        self.start_btn = RoundedButton(pad, text="Получить код", height=42,
                                       command=self._start, bg=bg)
        self.start_btn.grid(row=6, column=0, sticky="ew")

        self.code_caption = tk.Label(pad, text="Код для входа:", bg=bg,
                                     fg=MUTED, font=font(9))
        self.code_caption.grid(row=7, column=0, sticky="w", pady=(14, 4))
        self.code_label = tk.Label(pad, text="", bg=CARD_SOFT, fg=FG,
                                   font=font(24, "bold"), pady=8)
        self.code_label.grid(row=8, column=0, sticky="ew")
        self.link_label = tk.Label(pad, text="", bg=bg, fg=MUTED,
                                   font=font(8), wraplength=360,
                                   justify="left")
        self.link_label.grid(row=9, column=0, sticky="w", pady=(6, 8))
        code_buttons = tk.Frame(pad, bg=bg)
        code_buttons.grid(row=10, column=0, sticky="ew")
        self.site_btn = ttk.Button(code_buttons, text="Открыть сайт",
                                   command=self._open_site)
        self.site_btn.pack(side="left")
        self.copy_btn = ttk.Button(code_buttons, text="Копировать код",
                                   command=self._copy_code)
        self.copy_btn.pack(side="left", padx=(8, 0))
        self.code_buttons = code_buttons
        for widget in (self.code_caption, self.code_label, self.link_label,
                       self.code_buttons):
            widget.grid_remove()

        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(pad, textvariable=self.status_var, bg=bg,
                                     fg=ACCENT, font=font(9), wraplength=360,
                                     justify="left")
        self.status_label.grid(row=11, column=0, sticky="w", pady=(10, 0))
        self.error_var = tk.StringVar(value="")
        self.error_label = tk.Label(pad, textvariable=self.error_var, bg=bg,
                                    fg=DANGER, font=font(9), wraplength=360,
                                    justify="left")
        self.error_label.grid(row=12, column=0, sticky="w", pady=(4, 0))

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())
        try:
            icon = master.iconbitmap()
            if icon:
                self.iconbitmap(icon)
        except tk.TclError:
            pass
        self._fit()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.after(120, self.client_entry.focus_set)

    def _fit(self) -> None:
        self.update_idletasks()
        width = max(400, self.winfo_reqwidth())
        height = self.winfo_reqheight()
        master = self.master
        try:
            x = master.winfo_rootx() + (master.winfo_width() - width) // 2
            y = master.winfo_rooty() + (master.winfo_height() - height) // 2
        except tk.TclError:
            x = y = 200
        self.geometry("%dx%d+%d+%d" % (width, height, max(0, x), max(0, y)))
        dark_titlebar(self)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.start_btn.set_enabled(not busy)
        self.start_btn.set_text("Ожидаю подтверждение…" if busy else "Получить код")
        self.client_entry.configure(state="disabled" if busy else "normal")
        state = "disabled" if busy else "normal"
        self.site_btn.configure(state=state)
        self.copy_btn.configure(state=state)

    def show_code(self, info: dict) -> None:
        self._code = str(info.get("user_code") or "")
        self._uri = str(info.get("verification_uri") or self._uri)
        self.error_var.set("")
        self.code_label.configure(text=self._code)
        self.link_label.configure(
            text="Откройте %s и введите код. Окно можно не закрывать — "
                 "вход завершится автоматически." % self._uri)
        for widget in (self.code_caption, self.code_label, self.link_label,
                       self.code_buttons):
            widget.grid()
        self.status_var.set("Ожидаю подтверждение входа…")
        self._fit()

    def show_error(self, text: str) -> None:
        self.error_var.set(text)
        self.status_var.set("")
        self._fit()

    def set_status(self, text: str) -> None:
        self.status_var.set(text)

    def close(self) -> None:
        try:
            self._on_cancel()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    def _start(self) -> None:
        if self._busy:
            return
        client_id = self.client_var.get().strip()
        if not client_id:
            self.show_error("Укажите client_id приложения Azure.")
            return
        self.error_var.set("")
        self.status_var.set("Запрашиваю код у Microsoft…")
        self.set_busy(True)
        self._on_start(client_id)

    def _open_site(self) -> None:
        webbrowser.open(self._uri)

    def _copy_code(self) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(self._code)
            self.set_status("Код скопирован в буфер обмена.")
        except tk.TclError:
            pass


class ThemeTile(tk.Frame):
    """Мини-превью палитры для выбора темы в настройках."""

    def __init__(self, master, palette, label, active=False, command=None,
                 bg=None):
        bg = BG if bg is None else bg
        super().__init__(master, bg=bg)
        self._command = command
        self.canvas = tk.Canvas(self, width=94, height=46, bg=bg,
                                highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack()
        self._draw(palette, active)
        self.label = tk.Label(self, text=label, bg=bg,
                              fg=ACCENT if active else MUTED,
                              font=font(8, "bold" if active else "normal"),
                              cursor="hand2")
        self.label.pack(anchor="w", pady=(2, 0))
        for widget in (self.canvas, self.label):
            widget.bind("<Button-1>", self._click)

    def _draw(self, palette, active):
        canvas = self.canvas
        canvas.delete("all")
        outline = ACCENT if active else palette["BORDER"]
        round_rect(canvas, 1, 1, 93, 45, 10, fill=palette["BG"],
                   outline=outline, width=2)
        round_rect(canvas, 9, 9, 56, 37, 6, fill=palette["CARD"],
                   outline=palette["BORDER"], width=1)
        canvas.create_line(15, 17, 50, 17, fill=palette["MUTED"], width=2)
        canvas.create_line(15, 23, 42, 23, fill=palette["SUBTLE"], width=2)
        round_rect(canvas, 15, 28, 44, 33, 2, fill=palette["ACCENT"],
                   outline="")
        round_rect(canvas, 64, 14, 86, 34, 5, fill=palette["ACCENT"],
                   outline="")
        canvas.create_oval(70, 20, 74, 24, fill=palette["ON_ACCENT"],
                           outline="")

    def _click(self, _event=None):
        if self._command:
            self._command()


class TabBar(tk.Frame):
    """Переключатель вкладок с подчёркиванием активной."""

    def __init__(self, master, options, variable, command=None, bg=None):
        bg = BG if bg is None else bg
        super().__init__(master, bg=bg)
        self._var = variable
        self._command = command
        self._bg = bg
        self._tabs = {}
        for value, label in options:
            box = tk.Frame(self, bg=bg)
            box.pack(side="left", padx=(0, 22))
            text = tk.Label(box, text=label, bg=bg, fg=MUTED, font=font(10),
                            cursor="hand2", padx=2, pady=3)
            text.pack(fill="x")
            line = tk.Frame(box, bg=bg, height=2)
            line.pack(fill="x")
            self._tabs[value] = (text, line)
            for widget in (box, text, line):
                widget.bind("<Button-1>", lambda _e, v=value: self._select(v))
        try:
            variable.trace_add("write", lambda *_: self._refresh())
        except AttributeError:  # старые версии Tk
            variable.trace("w", lambda *_: self._refresh())
        self._refresh()

    def _select(self, value):
        self._var.set(value)
        if self._command:
            self._command()

    def _refresh(self):
        try:
            current = self._var.get()
            for value, (label, line) in self._tabs.items():
                active = value == current
                label.configure(fg=FG if active else MUTED,
                                font=font(10, "bold" if active else "normal"))
                line.configure(bg=ACCENT if active else self._bg)
        except tk.TclError:  # старый TabBar после пересборки интерфейса
            pass

    def set_label(self, value, text: str) -> None:
        if value in self._tabs:
            self._tabs[value][0].configure(text=text)
