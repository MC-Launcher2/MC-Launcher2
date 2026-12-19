# -*- coding: utf-8 -*-
"""Минималистичный лаунчер Minecraft — интерфейс в духе современных лаунчеров.

Запуск:  py main.py
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import auth
import ai_builder
import backups
import core
import crash
import curseforge
import ely_skin
import game_settings
import instances
import integrity
import java_runtime
import modrinth
import mrpack
import optimization
import resourcepacks
import shaders
import ui
import updater
import worlds

if getattr(sys, "frozen", False):
    # В собранном MC Launcher.exe конфиг лежит рядом с EXE, а ресурсы
    # (иконки) могут быть упакованы внутрь PyInstaller.
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
else:
    APP_DIR = Path(__file__).resolve().parent
    RESOURCE_DIR = APP_DIR
CONFIG_PATH = APP_DIR / "config.json"
APP_VERSION = "1.8.0"


def resource_path(name: str) -> Path:
    for folder in (APP_DIR, RESOURCE_DIR):
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return APP_DIR / name
DEFAULT_GAME_DIR = Path(os.path.expandvars(r"%APPDATA%")) / ".minecraft"

CONFIG_DEFAULTS = {
    "username": "Player",
    "version": "",
    "memory_mb": 2048,
    "java_path": "",
    "show_snapshots": False,
    "loader": "vanilla",
    "loader_version": "",
    "fabric": False,
    "fabric_loader": "",
    "game_dir": str(DEFAULT_GAME_DIR),
    "ely_account": {},
    "microsoft_account": {},
    "microsoft_client_id": "",
    "theme": ui.DEFAULT_THEME,
    "curseforge_api_key": "",
    "ai_provider": "ollama",
    "ai_base_url": "",
    "ai_model": "",
    "ai_api_key": "",
    "update_url": "",
    "check_updates": True,
    "instances": [],
    "active_instance": "",
}

LOADER_ORDER = ("vanilla", "fabric", "quilt", "forge", "neoforge")
LOADER_CHOICES = tuple(core.LOADER_NAMES[key] for key in LOADER_ORDER)
MODDED_LOADERS = ("fabric", "quilt", "forge", "neoforge")


def _enable_dpi_awareness() -> None:
    """Чёткий текст на экранах с масштабом 125/150%.

    Без этого Windows растягивает готовую картинку окна и шрифты выглядят
    размытыми и полупрозрачными. Вызывать строго до создания tk.Tk().
    """
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
    except Exception:  # noqa: BLE001 - старые версии Windows
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


class SkinChangeDialog(tk.Toplevel):
    """Диалог загрузки нового скина на Ely.by. Пароль нигде не сохраняется."""

    def __init__(self, master, default_login: str, submit, bg=None) -> None:
        bg = ui.BG if bg is None else bg
        super().__init__(master)
        self._submit_cb = submit
        self._bg = bg
        self._busy = False
        self._data = None
        self._path = ""
        self._preview = None
        self.title("Сменить скин на Ely.by")
        self.configure(bg=bg)
        self.resizable(False, False)
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self.close)

        pad = tk.Frame(self, bg=bg, padx=26, pady=22)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="ELY.BY", bg=bg, fg=ui.ACCENT,
                 font=ui.font(8, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="Сменить скин", bg=bg, fg=ui.FG,
                 font=ui.font(16, "bold")).grid(row=1, column=0, sticky="w",
                                                pady=(2, 0))
        tk.Label(pad, text="PNG 64×64 (подойдёт и старый 64×32), не больше "
                           "192 КБ. Файл загрузится на Ely.by и сразу "
                           "наденется на аккаунт.",
                 bg=bg, fg=ui.MUTED, font=ui.font(9), justify="left",
                 wraplength=368).grid(row=2, column=0, sticky="w",
                                      pady=(3, 12))

        self.login_var = tk.StringVar(value=default_login or "")
        self.pass_var = tk.StringVar()
        self.code_var = tk.StringVar()

        tk.Label(pad, text="Логин или e-mail Ely.by", bg=bg, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=3, column=0, sticky="w")
        self.login_entry = ttk.Entry(pad, textvariable=self.login_var,
                                     font=ui.font(10))
        self.login_entry.grid(row=4, column=0, sticky="ew", pady=(4, 10),
                              ipady=3)

        tk.Label(pad, text="Пароль Ely.by", bg=bg, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=5, column=0, sticky="w")
        self.pass_entry = ttk.Entry(pad, textvariable=self.pass_var,
                                    show="*", font=ui.font(10))
        self.pass_entry.grid(row=6, column=0, sticky="ew", pady=(4, 10),
                             ipady=3)

        self.code_label = tk.Label(pad, text="Код 2FA (если включён)",
                                   bg=bg, fg=ui.MUTED, font=ui.font(9))
        self.code_entry = ttk.Entry(pad, textvariable=self.code_var,
                                    font=ui.font(10))
        self.code_label.grid(row=7, column=0, sticky="w")
        self.code_entry.grid(row=8, column=0, sticky="ew", pady=(4, 10),
                             ipady=3)
        self.code_label.grid_remove()
        self.code_entry.grid_remove()

        file_row = tk.Frame(pad, bg=bg)
        file_row.grid(row=9, column=0, sticky="ew", pady=(0, 10))
        file_row.columnconfigure(1, weight=1)
        self.preview = tk.Canvas(file_row, width=92, height=112,
                                 bg=ui.CARD_SOFT, highlightthickness=1,
                                 highlightbackground=ui.BORDER, bd=0)
        self.preview.grid(row=0, column=0, rowspan=2, sticky="w")
        self.preview.create_text(46, 56, text="PNG", fill=ui.MUTED,
                                 font=ui.font(10, "bold"))
        self.pick_btn = ui.RoundedButton(
            file_row, text="Выбрать PNG…", height=36, width=160,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG, bg=bg,
            font_=ui.font(9, "bold"), command=self._pick_file)
        self.pick_btn.grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.file_label = tk.Label(
            file_row, text="Файл не выбран", bg=bg, fg=ui.MUTED,
            font=ui.font(8), justify="left", anchor="w", wraplength=200)
        self.file_label.grid(row=1, column=1, sticky="nw", padx=(12, 0),
                             pady=(6, 0))

        self.error_var = tk.StringVar(value="")
        tk.Label(pad, textvariable=self.error_var, bg=bg, fg=ui.DANGER,
                 font=ui.font(9), wraplength=368, justify="left").grid(
            row=10, column=0, sticky="w", pady=(0, 6))
        self.status_var = tk.StringVar(value="")
        tk.Label(pad, textvariable=self.status_var, bg=bg, fg=ui.MUTED,
                 font=ui.font(8), justify="left", wraplength=368).grid(
            row=11, column=0, sticky="w", pady=(0, 8))

        self.submit_btn = ui.RoundedButton(
            pad, text="Загрузить и надеть", height=44, width=420,
            fill=ui.ACCENT, hover=ui.ACCENT_HOVER, fg=ui.ON_ACCENT, bg=bg,
            font_=ui.font(10, "bold"), command=self._submit)
        self.submit_btn.grid(row=12, column=0, sticky="ew")

        bottom = tk.Frame(pad, bg=bg)
        bottom.grid(row=13, column=0, sticky="ew", pady=(10, 0))
        bottom.columnconfigure(1, weight=1)
        site = tk.Label(bottom, text="Открыть сайт Ely.by ↗", bg=bg,
                        fg=ui.ACCENT, font=ui.font(8), cursor="hand2")
        site.grid(row=0, column=0, sticky="w")
        site.bind("<Button-1>",
                  lambda _e: webbrowser.open(ely_skin.SKIN_PAGE))
        cancel = tk.Label(bottom, text="Закрыть", bg=bg, fg=ui.MUTED,
                          font=ui.font(8), cursor="hand2")
        cancel.grid(row=0, column=2, sticky="e")
        cancel.bind("<Button-1>", lambda _e: self.close())

        for entry in (self.login_entry, self.pass_entry, self.code_entry):
            entry.bind("<Return>", lambda _e: self._submit())
        self.bind("<Escape>", lambda _e: self.close())
        self.update_idletasks()
        self.geometry("+%d+%d" % (
            master.winfo_rootx() + max(0, (master.winfo_width() - 432) // 2),
            master.winfo_rooty() + 90))
        try:
            self.login_entry.focus_set()
        except tk.TclError:
            pass

    # --- выбор файла и превью ----------------------------------------------
    def _pick_file(self) -> None:
        if self._busy:
            return
        path = filedialog.askopenfilename(
            parent=self, title="Выберите PNG-скин",
            filetypes=[("Скин Minecraft (PNG)", "*.png"),
                       ("Все файлы", "*.*")])
        if not path:
            return
        try:
            data, image = ely_skin.validate_skin_file(path)
        except ely_skin.SkinError as exc:
            self._data = None
            self._path = ""
            self.file_label.configure(text="Файл не подходит")
            self._show_preview(None)
            self.show_error(exc.message)
            return
        self._data = data
        self._path = path
        self.show_error("")
        self.status_var.set("")
        self.file_label.configure(
            text="%s\n%.1f КБ • PNG готов к загрузке"
                 % (Path(path).name, max(0.1, len(data) / 1024.0)))
        self._show_preview(image)

    def _show_preview(self, image) -> None:
        self.preview.delete("all")
        self._preview = None
        if image is None:
            self.preview.create_text(46, 56, text="PNG", fill=ui.MUTED,
                                     font=ui.font(10, "bold"))
            return
        try:
            from PIL import ImageTk
            rendered = ely_skin.render_skin(image, slim=False, yaw=-30,
                                            pitch=8, width=88, height=108,
                                            supersample=2)
            self._preview = ImageTk.PhotoImage(rendered)
            self.preview.create_image(46, 56, image=self._preview)
        except Exception:  # noqa: BLE001
            self.preview.create_text(46, 56, text="PNG", fill=ui.MUTED,
                                     font=ui.font(10, "bold"))

    # --- отправка и состояние ----------------------------------------------
    def _submit(self) -> None:
        if self._busy:
            return
        login = self.login_var.get().strip()
        password = self.pass_var.get()
        totp = self.code_var.get().strip()
        if not login or not password:
            self.show_error("Введите логин и пароль Ely.by.")
            return
        if self._data is None:
            self.show_error("Выберите PNG-файл скина кнопкой «Выбрать PNG…».")
            return
        self.show_error("")
        self.status_var.set("Вхожу на Ely.by…")
        self._submit_cb(login, password, totp, self._path, self._data)

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        try:
            self.submit_btn.set_enabled(not self._busy)
            self.submit_btn.set_text("Загружаю…" if self._busy
                                     else "Загрузить и надеть")
            self.pick_btn.set_enabled(not self._busy)
            state = "disabled" if self._busy else "normal"
            for entry in (self.login_entry, self.pass_entry,
                          self.code_entry):
                entry.configure(state=state)
        except tk.TclError:
            pass

    def set_status(self, text: str) -> None:
        try:
            self.status_var.set(text or "")
        except tk.TclError:
            pass

    def show_error(self, text: str, needs_2fa: bool = False) -> None:
        try:
            self.error_var.set(text or "")
            if needs_2fa:
                self.code_label.grid()
                self.code_entry.grid()
                try:
                    self.code_entry.focus_set()
                except tk.TclError:
                    pass
        except tk.TclError:
            pass

    def close(self) -> None:
        try:
            self.destroy()
        except tk.TclError:
            pass
        master = self.master
        if master is not None and getattr(master, "_skin_dialog", None) is self:
            master._skin_dialog = None
        if master is not None:
            try:
                master.after(80, lambda: ui.dark_titlebar(master))
            except (tk.TclError, AttributeError):
                pass


class LauncherApp(tk.Tk):
    def __init__(self) -> None:
        _enable_dpi_awareness()
        super().__init__()
        self._sync_tk_scaling()
        self.cfg = self._load_config()
        instances.ensure(self.cfg)
        self.theme = ui.set_theme(self.cfg.get("theme") or ui.DEFAULT_THEME)
        self.title("MC Launcher")
        self.geometry("980x680")
        self.minsize(860, 600)
        self.configure(bg=ui.BG)
        icon = resource_path("icon.ico")
        if icon.is_file():
            try:
                self.iconbitmap(default=str(icon))
            except tk.TclError:
                pass
        self.after(400, lambda: ui.dark_titlebar(self))
        self.bind("<FocusIn>",
                  lambda e: ui.dark_titlebar(self) if e.widget is self else None,
                  add="+")

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.versions: list = []
        self.java_choices: dict = {}
        self.java_major: dict = {}
        self.busy = False
        self.proc = None
        self._xml_meta = None
        self.required_java = None
        self.loader = "vanilla"
        self.loader_version = ""
        self._logo_img = None
        self.account = None
        self.login_dialog = None
        self._ms_cancel = None
        self._loader_pickers: dict = {}
        self._loader_version_seq = 0
        self.current_screen = "home"
        self._sidebar_compact = None
        self.status_color = ui.MUTED

        self.mod_query_var = tk.StringVar()
        self.mod_sort_var = tk.StringVar(value=modrinth.SORTS[0][1])
        self.mod_tab_var = tk.StringVar(value="search")
        self.mod_source = "modrinth"
        self.mod_source_tiles: dict = {}
        self.cf_key_var = tk.StringVar()
        self.cf_key_entry = None
        self.mod_hits: list = []
        self.mod_offset = 0
        self.mod_total = 0
        self.mod_search_seq = 0
        self._mod_search_key = None
        self._mod_icons: dict = {}
        self._mod_icon_images: dict = {}
        self._installed_icons: dict = {}
        self._installed_icon_cache: dict = {}
        self._mod_buttons: dict = {}
        self._mod_more = None
        self.installed_mods: list = []
        self.installed_ids: set = set()
        self.installed_loaded = False
        self._mods_scanning = False
        self._mods_rescan = False
        self._mods_scan_target = ""
        self.mod_updates: dict = {}
        self._updates_checking = False
        self._updates_scan_target = ""
        self._mods_updating = False
        self._launcher_update_busy = False
        self._launcher_update = None
        self._export_busy = False

        self.shader_query_var = tk.StringVar()
        self.shader_sort_var = tk.StringVar(value=modrinth.SORTS[0][1])
        self.shader_tab_var = tk.StringVar(value="search")
        self.shader_hits: list = []
        self.shader_offset = 0
        self.shader_total = 0
        self.shader_search_seq = 0
        self._shader_search_key = None
        self._shader_more = None
        self.shader_installed: list = []
        self._shader_installing = False

        self.tools_tab_var = tk.StringVar(value="resource_search")
        self.resource_query_var = tk.StringVar()
        self.resource_sort_var = tk.StringVar(value=modrinth.SORTS[0][1])
        self.resource_hits: list = []
        self.resource_offset = 0
        self.resource_total = 0
        self.resource_search_seq = 0
        self._resource_search_key = None
        self._resource_more = None
        self.resource_installed: list = []
        self._resource_installing = False

        self._optimization_busy = False
        self._fps_busy = False
        self._backup_busy = False
        self.backups_list: list = []
        self._integrity_busy = False
        self._integrity_report = None
        self._mrpack_busy = False

        # вкладка «Аккаунт»: скин Ely.by, 3D-превью и миры сборки
        self._skin_tex_key = None
        self._skin_image_key = None
        self._skin_tex: dict = {}
        self._skin_image = None
        self._skin_slim = False
        self._skin_error = ""
        self._skin_seq = 0
        self._skin_busy = False
        self._skin_yaw = 28.0
        self._skin_pitch = 10.0
        self._skin_zoom = 1.0
        self._skin_dragging = False
        self._skin_drag = None
        self._skin_photo = None
        self._skin_render_after = None
        self._skin_avatar_photos: dict = {}
        self._skin_dialog = None
        self._skin_change_busy = False
        self._worlds: list = []
        self._worlds_key = None
        self._worlds_seq = 0
        self._worlds_busy = False
        self._world_icon_cache: dict = {}

        self._java_download = False
        self._java_prompted = ""
        self._java_scanned = False

        self.nick_var = tk.StringVar()
        self.ver_var = tk.StringVar()
        self.snap_var = tk.BooleanVar(value=False)
        self.loader_var = tk.StringVar(value=core.LOADER_NAMES["vanilla"])
        self.java_var = tk.StringVar()
        self.dir_var = tk.StringVar()
        self.mem_value = tk.DoubleVar(value=2048)

        self.ai_conf = ai_builder.settings(self.cfg)
        self.ai_provider_var = tk.StringVar(
            value=ai_builder.provider_label(self.ai_conf["provider"]))
        self.ai_model_var = tk.StringVar(value=self.ai_conf["model"])
        self.ai_base_var = tk.StringVar(value=self.ai_conf["base_url"])
        self.ai_key_var = tk.StringVar(value=self.ai_conf["api_key"])
        self.ai_status_var = tk.StringVar(value="Подключение не проверено")
        self.ai_version_var = tk.StringVar()
        self.ai_loader_var = tk.StringVar(
            value=core.LOADER_NAMES.get(
                self.cfg.get("loader") if self.cfg.get("loader") in
                MODDED_LOADERS else "fabric", "Fabric"))
        self.ai_pc_var = tk.StringVar(value=ai_builder.PC_CHOICES[1])
        self.ai_count_var = tk.StringVar(value="12")
        self.ai_plan = None
        self._ai_busy = False
        self._ai_checking = False

        self._setup_style()
        curseforge.configure(self.cfg.get("curseforge_api_key") or "")
        self._build()
        self._apply_config()

        self.bind("<Configure>", self._on_window_configure, add="+")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._drain_id = self.after(100, self._drain)
        self._reload_versions()
        threading.Thread(target=self._detect_java, daemon=True).start()
        if self.account is not None:
            threading.Thread(target=self._restore_account, daemon=True).start()
        if self.cfg.get("check_updates", True):
            self.after(8000, lambda: self._check_launcher_update(silent=True))

    def _sync_tk_scaling(self) -> None:
        """Подгоняет масштаб шрифтов Tk под реальный DPI монитора."""
        if os.name != "nt":
            return
        dpi = 0
        try:
            hwnd = (ctypes.windll.user32.GetParent(self.winfo_id())
                    or self.winfo_id())
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
        except Exception:  # noqa: BLE001 - Win10 до 1607
            pass
        if not dpi:
            try:
                dpi = ctypes.windll.user32.GetDpiForSystem()
            except Exception:  # noqa: BLE001
                dpi = 96
        # Выше 125% интерфейс не рассчитан: фиксированные размеры карточек
        # и отступов не масштабируются, поэтому крупные шрифты наезжают
        # друг на друга. Ограничиваемся 120 DPI.
        dpi = min(dpi, 120)
        try:
            self.tk.call("tk", "scaling", dpi / 72.0)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ UI --
    def _setup_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=ui.BG, foreground=ui.FG,
                        fieldbackground=ui.CARD, bordercolor=ui.BORDER,
                        focuscolor=ui.BORDER, font=ui.font(10))
        style.configure("TCombobox", fieldbackground=ui.CARD,
                        background=ui.CARD, foreground=ui.FG,
                        arrowcolor=ui.MUTED, bordercolor=ui.BORDER,
                        lightcolor=ui.CARD, darkcolor=ui.CARD, padding=6)
        style.map("TCombobox",
                  fieldbackground=[("readonly", ui.CARD)],
                  foreground=[("readonly", ui.FG)],
                  selectbackground=[("readonly", ui.CARD)],
                  selectforeground=[("readonly", ui.FG)],
                  bordercolor=[("focus", ui.ACCENT)])
        style.configure("TEntry", fieldbackground=ui.CARD, foreground=ui.FG,
                        insertcolor=ui.FG, bordercolor=ui.BORDER,
                        lightcolor=ui.CARD, darkcolor=ui.CARD, padding=6)
        style.map("TEntry", bordercolor=[("focus", ui.ACCENT)],
                  foreground=[("readonly", ui.MUTED)])
        style.configure("TButton", background=ui.CARD_SOFT, foreground=ui.FG,
                        bordercolor=ui.BORDER, padding=(14, 6), font=ui.font(9))
        style.map("TButton", background=[("active", ui.CARD_HOVER)],
                  bordercolor=[("active", ui.BORDER)])
        style.configure("Horizontal.TScale", background=ui.CARD,
                        troughcolor=ui.CARD_SOFT, bordercolor=ui.CARD,
                        lightcolor=ui.ACCENT, darkcolor=ui.ACCENT)
        style.configure("Vertical.TScrollbar", background=ui.CARD_SOFT,
                        troughcolor=ui.CARD, bordercolor=ui.CARD,
                        arrowcolor=ui.MUTED, lightcolor=ui.CARD_SOFT,
                        darkcolor=ui.CARD_SOFT)
        style.map("Vertical.TScrollbar",
                  background=[("active", ui.CARD_HOVER)])
        self.option_add("*TCombobox*Listbox.background", ui.CARD)
        self.option_add("*TCombobox*Listbox.foreground", ui.FG)
        self.option_add("*TCombobox*Listbox.selectBackground", ui.ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", ui.ON_ACCENT)
        self.option_add("*TCombobox*Listbox.font", ui.font(9))

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()

        self.content = tk.Frame(self, bg=ui.BG)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.rowconfigure(1, weight=1)
        self.content.columnconfigure(0, weight=1)
        self._build_topbar()

        self.screen_host = tk.Frame(self.content, bg=ui.BG)
        self.screen_host.grid(row=1, column=0, sticky="nsew")
        self.screen_host.rowconfigure(0, weight=1)
        self.screen_host.columnconfigure(0, weight=1)

        self.screens = {"home": self._build_home(),
                        "account": self._build_account(),
                        "instances": self._build_instances(),
                        "ai": self._build_ai(),
                        "mods": self._build_mods(),
                        "shaders": self._build_shaders(),
                        "tools": self._build_tools(),
                        "log": self._build_log(),
                        "settings": self._build_settings()}
        for frame in self.screens.values():
            frame.grid(row=0, column=0, sticky="nsew")
        self._update_sidebar_mode(self.winfo_width()
                                  if self.winfo_width() > 1 else 980)
        self._show("home")

    def _build_topbar(self) -> None:
        bar = tk.Frame(self.content, bg=ui.BG, height=70)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.columnconfigure(1, weight=1)

        left = tk.Frame(bar, bg=ui.BG)
        left.grid(row=0, column=0, sticky="w", padx=(24, 0), pady=(12, 0))
        tk.Label(left, text="MC Launcher", bg=ui.BG, fg=ui.FG,
                 font=ui.font(12, "bold")).pack(anchor="w")
        self.topbar_sub = tk.Label(left, text="Играть", bg=ui.BG,
                                   fg=ui.MUTED, font=ui.font(8))
        self.topbar_sub.pack(anchor="w")

        center = tk.Frame(bar, bg=ui.BG)
        center.grid(row=0, column=1, sticky="w", padx=24, pady=(14, 0))
        status_row = tk.Frame(center, bg=ui.BG)
        status_row.pack(anchor="w")
        self.status_dot = tk.Label(status_row, text="●", bg=ui.BG,
                                   fg=ui.SUCCESS, font=ui.font(8))
        self.status_dot.pack(side="left", padx=(0, 6))
        self.status_var = tk.StringVar(value="Готов к запуску")
        self.status_label = tk.Label(status_row, textvariable=self.status_var,
                                     bg=ui.BG, fg=ui.MUTED,
                                     font=ui.font(9))
        self.status_label.pack(side="left")
        self.percent_var = tk.StringVar(value="")
        self.percent_label = tk.Label(status_row, textvariable=self.percent_var,
                                      bg=ui.BG, fg=ui.MUTED,
                                      font=ui.font(8, "bold"))
        self.percent_label.pack(side="left", padx=(10, 0))
        self.top_meta = tk.Label(center, text="", bg=ui.BG, fg=ui.SUBTLE,
                                  font=ui.font(8))
        self.top_meta.pack(anchor="w", pady=(1, 0))

        right = tk.Frame(bar, bg=ui.BG)
        right.grid(row=0, column=2, sticky="e", padx=(0, 24), pady=(12, 0))
        ui.RoundedButton(right, text="◐", height=38, width=38, bg=ui.BG,
                         fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
                         font_=ui.font(13), command=self._cycle_theme).pack(
            side="left", padx=(0, 10))

        chip = ui.Card(right, height=52, width=224, padding=5, radius=14,
                       fill=ui.CARD, bg=ui.BG)
        chip.pack(side="left")
        body = chip.body
        body.columnconfigure(1, weight=1)
        self.avatar = ui.Avatar(body, letter="P", size=34, bg=ui.CARD)
        self.avatar.grid(row=0, column=0, rowspan=2, sticky="w")
        self.chip_nick = tk.Label(body, text="Player", bg=ui.CARD, fg=ui.FG,
                                  font=ui.font(9, "bold"), anchor="w")
        self.chip_nick.grid(row=0, column=1, sticky="w", padx=(7, 0))
        self.chip_ver = tk.Label(body, text="", bg=ui.CARD, fg=ui.MUTED,
                                 font=ui.font(8), anchor="w")
        self.chip_ver.grid(row=1, column=1, sticky="w", padx=(7, 0))
        for widget in (chip, body, self.avatar, self.chip_nick,
                       self.chip_ver):
            widget.bind("<Button-1>", lambda _e: self._show("settings"))
            try:
                widget.configure(cursor="hand2")
            except tk.TclError:
                pass

    def _build_sidebar(self) -> None:
        self._sidebar_compact = None
        bar = tk.Frame(self, bg=ui.SIDEBAR, width=196)
        self.sidebar = bar
        bar.grid(row=0, column=0, sticky="ns")
        bar.grid_propagate(False)
        bar.columnconfigure(0, weight=1)
        bar.rowconfigure(3, weight=1)

        # --- фирменный блок ------------------------------------------------
        brand = tk.Frame(bar, bg=ui.SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", padx=12, pady=(18, 12))
        self.sidebar_brand = brand
        image = resource_path("icon_64.png")
        if image.is_file():
            raw = tk.PhotoImage(file=str(image))
            self._logo_img = raw.subsample(2, 2)
            icon = tk.Label(brand, image=self._logo_img, bg=ui.SIDEBAR,
                            bd=0)
        else:
            icon = tk.Label(brand, text="M", bg=ui.ACCENT, fg=ui.ON_ACCENT,
                            font=ui.font(14, "bold"), width=2, height=1)
        self.sidebar_icon = icon
        icon.grid(row=0, column=0, rowspan=2)
        self.brand_text = tk.Frame(brand, bg=ui.SIDEBAR)
        self.brand_text.grid(row=0, column=1, rowspan=2, sticky="w",
                             padx=(10, 0))
        tk.Label(self.brand_text, text="MC Launcher", bg=ui.SIDEBAR,
                 fg=ui.FG, font=ui.font(11, "bold")).pack(anchor="w")
        tk.Label(self.brand_text, text="лаунчер", bg=ui.SIDEBAR,
                 fg=ui.ACCENT, font=ui.font(7, "bold")).pack(anchor="w")

        self.sidebar_caption = tk.Label(
            bar, text="РАЗДЕЛЫ", bg=ui.SIDEBAR, fg=ui.SUBTLE,
            font=ui.font(7, "bold"), anchor="w")
        self.sidebar_caption.grid(row=1, column=0, sticky="ew", padx=20,
                                  pady=(6, 8))

        items = (("home", "▶", "Играть", "Играть"),
                 ("account", "◉", "Аккаунт", "Аккаунт"),
                 ("instances", "▤", "Сборки", "Сборки"),
                 ("ai", "✧", "ИИ-сборка", "ИИ"),
                 ("mods", "▦", "Моды", "Моды"),
                 ("shaders", "✦", "Шейдеры", "Шейдеры"),
                 ("tools", "▧", "Инструменты", "Сервис"),
                 ("log", "≡", "Лог", "Лог"))

        nav_full = tk.Frame(bar, bg=ui.SIDEBAR)
        nav_full.grid(row=2, column=0, sticky="ew")
        self.nav_full_frame = nav_full
        nav_compact = tk.Frame(bar, bg=ui.SIDEBAR)
        nav_compact.grid(row=2, column=0, sticky="ew")
        nav_compact.grid_remove()
        self.nav_compact_frame = nav_compact

        self.nav = {}
        self.nav_compact = {}
        for key, glyph, label, short in items:
            button = ui.NavButton(
                nav_full, glyph, label,
                command=lambda k=key: self._show(k), bg=ui.SIDEBAR)
            button.pack(fill="x", padx=8, pady=2)
            self.nav[key] = button
            rail = ui.RailButton(
                nav_compact, glyph, short,
                command=lambda k=key: self._show(k), bg=ui.SIDEBAR)
            rail.pack(pady=1)
            self.nav_compact[key] = rail

        tk.Frame(bar, bg=ui.BORDER, height=1).grid(
            row=4, column=0, sticky="ew", padx=14, pady=(8, 8))

        settings_full = tk.Frame(bar, bg=ui.SIDEBAR)
        settings_full.grid(row=5, column=0, sticky="ew")
        self.settings_full = settings_full
        settings = ui.NavButton(
            settings_full, "⚙", "Настройки",
            command=lambda: self._show("settings"), bg=ui.SIDEBAR)
        settings.pack(fill="x", padx=8, pady=(0, 2))
        self.nav["settings"] = settings

        settings_compact = tk.Frame(bar, bg=ui.SIDEBAR)
        settings_compact.grid(row=5, column=0, sticky="ew")
        settings_compact.grid_remove()
        self.settings_compact = settings_compact
        settings_rail = ui.RailButton(
            settings_compact, "⚙", "Настройки",
            command=lambda: self._show("settings"), bg=ui.SIDEBAR)
        settings_rail.pack(pady=(0, 4))
        self.nav_compact["settings"] = settings_rail

        self.sidebar_version = tk.Label(
            bar, text="v" + APP_VERSION, bg=ui.SIDEBAR, fg=ui.SUBTLE,
            font=ui.font(7), anchor="center")
        self.sidebar_version.grid(row=6, column=0, sticky="ew",
                                  pady=(0, 12))

    def _on_window_configure(self, event) -> None:
        if getattr(event, "widget", None) is self:
            self._update_sidebar_mode(event.width)

    def _update_sidebar_mode(self, width=None) -> None:
        """На узком окне сворачивает подписи и оставляет панель иконок."""
        if width is None or width <= 1:
            width = self.winfo_width()
        compact = width < 940
        if compact == self._sidebar_compact:
            return
        self._sidebar_compact = compact
        try:
            self.sidebar.configure(width=84 if compact else 196)
            if compact:
                self.brand_text.grid_remove()
                self.sidebar_brand.columnconfigure(0, weight=1)
                self.sidebar_caption.grid_remove()
                self.nav_full_frame.grid_remove()
                self.nav_compact_frame.grid()
                self.settings_full.grid_remove()
                self.settings_compact.grid()
                self.sidebar_version.grid_remove()
            else:
                self.brand_text.grid()
                self.sidebar_brand.columnconfigure(0, weight=0)
                self.sidebar_caption.grid()
                self.nav_full_frame.grid()
                self.nav_compact_frame.grid_remove()
                self.settings_full.grid()
                self.settings_compact.grid_remove()
                self.sidebar_version.grid()
        except tk.TclError:
            pass

    def _page_header(self, page, title, subtitle):
        header = tk.Frame(page, bg=ui.BG)
        header.grid(row=0, column=0, sticky="ew", padx=26, pady=(4, 14))
        header.columnconfigure(0, weight=1)
        box = tk.Frame(header, bg=ui.BG)
        box.grid(row=0, column=0, sticky="w")
        tk.Frame(box, bg=ui.ACCENT, width=4).pack(side="left", fill="y",
                                                  padx=(0, 11))
        text = tk.Frame(box, bg=ui.BG)
        text.pack(side="left")
        tk.Label(text, text=title, bg=ui.BG, fg=ui.FG,
                 font=ui.font(19, "bold")).pack(anchor="w")
        tk.Label(text, text=subtitle, bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).pack(anchor="w", pady=(2, 0))
        return header

    def _build_home(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.columnconfigure(1, weight=0, minsize=236)
        page.rowconfigure(0, weight=1)
        page.rowconfigure(1, weight=0)

        # --- большой баннер ------------------------------------------------
        self.hero = ui.HeroBanner(page, height=320, bg=ui.BG)
        self.hero.grid(row=0, column=0, sticky="nsew", padx=(24, 14),
                       pady=(4, 14))

        panel = ui.Card(self.hero, height=134, padding=12, radius=16,
                        fill=ui.HERO_PANEL, bg=ui.HERO_PANEL)
        panel.place(relx=0.044, rely=0.96, anchor="sw", relwidth=0.912,
                    height=134)
        body = panel.body
        body.columnconfigure(0, weight=1)

        head = tk.Frame(body, bg=ui.HERO_PANEL)
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.home_instance = tk.Label(
            head, text="", bg=ui.HERO_PANEL, fg=ui.ACCENT,
            font=ui.font(8, "bold"), cursor="hand2")
        self.home_instance.grid(row=0, column=0, sticky="w")
        self.home_instance.bind("<Button-1>",
                                lambda _e: self._show("instances"))
        self.info_var = tk.StringVar(value="")
        tk.Label(head, textvariable=self.info_var, bg=ui.HERO_PANEL,
                 fg=ui.MUTED, font=ui.font(8)).grid(row=0, column=1,
                                                    sticky="e")

        row = tk.Frame(body, bg=ui.HERO_PANEL)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        row.columnconfigure(0, weight=1)
        self.ver_combo = ttk.Combobox(row, textvariable=self.ver_var,
                                      state="readonly", values=[],
                                      font=ui.font(10))
        self.ver_combo.grid(row=0, column=0, sticky="ew", ipady=2)
        self.ver_combo.bind("<<ComboboxSelected>>",
                            lambda _e: self._on_version_pick())
        self.play_btn = ui.RoundedButton(
            row, text="▶   ЗАПУСТИТЬ", height=46, width=176,
            fill=ui.LAUNCH, hover=ui.LAUNCH_HOVER, fg=ui.ON_LAUNCH,
            bg=ui.HERO_PANEL, font_=ui.font(9, "bold"),
            command=self._start_game)
        self.play_btn.grid(row=0, column=1, padx=(10, 0))

        footer = tk.Frame(body, bg=ui.HERO_PANEL)
        footer.grid(row=2, column=0, columnspan=2, sticky="ew",
                    pady=(8, 0))
        footer.columnconfigure(3, weight=1)
        tk.Label(footer, text="Загрузчик", bg=ui.HERO_PANEL, fg=ui.MUTED,
                 font=ui.font(8)).grid(row=0, column=0, padx=(0, 6))
        self.loader_combo = ttk.Combobox(
            footer, textvariable=self.loader_var, state="readonly",
            values=LOADER_CHOICES, width=11, font=ui.font(9))
        self.loader_combo.grid(row=0, column=1, ipady=1)
        self.loader_combo.bind("<<ComboboxSelected>>",
                               lambda _e: self._on_loader_change())
        self.snap_pill = ui.Pill(footer, "снапшоты", self.snap_var,
                                 command=self._reload_versions,
                                 bg=ui.HERO_PANEL)
        self.snap_pill.grid(row=0, column=2, padx=(8, 0))
        self.progress = ui.Progress(footer, height=5, bg=ui.HERO_PANEL,
                                    track=ui.CARD_SOFT)
        self.progress.grid(row=0, column=3, sticky="ew", padx=(14, 0))

        # --- карточка аккаунта ---------------------------------------------
        account = ui.Card(page, height=320, width=236, padding=18,
                          bg=ui.BG)
        account.grid(row=0, column=1, sticky="ns", padx=(0, 24),
                     pady=(4, 14))
        body = account.body
        tk.Label(body, text="АККАУНТ", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(7, "bold")).pack(anchor="w")
        self.home_acc_avatar = ui.Avatar(body, letter="P", size=84,
                                         bg=ui.CARD)
        self.home_acc_avatar.pack(pady=(14, 4))
        self.home_acc_name = tk.Label(body, text="Игрок", bg=ui.CARD,
                                      fg=ui.FG, font=ui.font(13, "bold"))
        self.home_acc_name.pack(pady=(4, 0))
        self.home_acc_sub = tk.Label(body, text="Оффлайн-профиль",
                                      bg=ui.CARD, fg=ui.MUTED,
                                      font=ui.font(8))
        self.home_acc_sub.pack(pady=(1, 0))
        self.home_acc_btn = ui.RoundedButton(
            body, text="Войти в Ely.by", height=36,
            fill=ui.ACCENT, hover=ui.ACCENT_HOVER, fg=ui.ON_ACCENT,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._open_login)
        self.home_acc_btn.pack(fill="x", pady=(16, 0))
        self.home_acc_instances = ui.RoundedButton(
            body, text="Ваши сборки", height=34, fill=ui.CARD_SOFT,
            hover=ui.CARD_HOVER, fg=ui.FG, bg=ui.CARD,
            font_=ui.font(9, "bold"),
            command=lambda: self._show("instances"))
        self.home_acc_instances.pack(fill="x", pady=(8, 0))
        self.home_acc_logout = tk.Label(body, text="Выйти...", bg=ui.CARD,
                                        fg=ui.MUTED, font=ui.font(8),
                                        cursor="hand2")
        self.home_acc_logout.pack(pady=(8, 0))
        self.home_acc_logout.bind("<Button-1>", lambda _e: self._logout())

        # --- нижний ряд карточек -------------------------------------------
        bottom = tk.Frame(page, bg=ui.BG)
        bottom.grid(row=1, column=0, columnspan=2, sticky="ew", padx=24,
                    pady=(0, 18))
        for index in range(5):
            bottom.columnconfigure(index, weight=1, uniform="banner")
        self.home_fps_card = ui.BannerCard(
            bottom, tag="ОПТИМИЗАЦИЯ", title="FPS+",
            subtitle="Sodium, Lithium и ещё моды", glyph="⚡",
            accent=ui.LAUNCH, height=146,
            command=self._fps_plus)
        self.home_mods_card = ui.BannerCard(
            bottom, tag="MODRINTH", title="Моды Modrinth",
            subtitle="Установка в один клик", glyph="▦",
            accent=ui.ACCENT, height=146,
            command=lambda: self._show("mods"))
        self.home_instances_card = ui.BannerCard(
            bottom, tag="ПРОФИЛИ", title="Сборки",
            subtitle="Отдельные миры и настройки", glyph="▤",
            accent=ui.LAUNCH, height=146,
            command=lambda: self._show("instances"))
        self.home_settings_card = ui.BannerCard(
            bottom, tag="JAVA • ПАМЯТЬ", title="Настройки",
            subtitle="Java, память и темы", glyph="⚙",
            accent=ui.ACCENT_HOVER, height=146,
            command=lambda: self._show("settings"))
        self.home_log_card = ui.BannerCard(
            bottom, tag="ЖУРНАЛ", title="Лог запуска",
            subtitle="Вывод игры и лаунчера", glyph="≡",
            accent=ui.SUCCESS, height=146,
            command=lambda: self._show("log"))
        cards = (self.home_fps_card, self.home_mods_card,
                 self.home_instances_card, self.home_settings_card,
                 self.home_log_card)
        for index, card in enumerate(cards):
            card.grid(row=0, column=index, sticky="nsew",
                      padx=(0 if index == 0 else 6, 0))

        return page

    def _build_log(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        header = self._page_header(page, "Лог",
                                   "Вывод игры и сообщения лаунчера")
        clear = ui.RoundedButton(
            header, text="Очистить", height=34, width=108,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(9, "bold"), command=self._clear_log)
        clear.grid(row=0, column=1, sticky="e")

        card = ui.Card(page, height=300, padding=16, bg=ui.BG)
        card.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 18))
        body = card.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        head = tk.Frame(body, bg=ui.CARD)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        head.columnconfigure(0, weight=1)
        tk.Label(head, text="Журнал", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(head, text="до 2000 строк", bg=ui.CARD, fg=ui.SUBTLE,
                 font=ui.font(8)).grid(row=0, column=1, sticky="e")

        wrap = tk.Frame(body, bg=ui.CARD)
        wrap.grid(row=1, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.log_text = tk.Text(wrap, height=18, wrap="none", bg=ui.CARD,
                                fg=ui.LOG_FG, insertbackground=ui.FG,
                                relief="flat", bd=0, highlightthickness=0,
                                font=("Consolas", 9), padx=4, pady=4)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(wrap, command=self.log_text.yview,
                               style="Vertical.TScrollbar")
        scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.log_text.configure(yscrollcommand=scroll.set, state="disabled")
        return page

    # ------------------------------------------------------------ instances --
    def _game_root(self) -> Path:
        return Path(self.cfg.get("game_dir") or DEFAULT_GAME_DIR)

    def _active_instance(self) -> dict:
        return instances.active(self.cfg) or {}

    def _instance_dir(self, instance: dict | None = None) -> Path:
        return instances.instance_dir(self._game_root(),
                                      instance or self._active_instance())

    def _build_instances(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        header = self._page_header(page, "Сборки",
                                   "Отдельные профили: версия, моды и миры")
        actions = tk.Frame(header, bg=ui.BG)
        actions.grid(row=0, column=1, sticky="e")
        import_btn = ui.RoundedButton(
            actions, text="Импорт .mrpack", height=36, width=132,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(9, "bold"), command=self._import_mrpack)
        import_btn.pack(side="left", padx=(0, 8))
        export_btn = ui.RoundedButton(
            actions, text="Экспорт .mrpack", height=36, width=132,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(9, "bold"), command=self._export_active_instance)
        export_btn.pack(side="left", padx=(0, 8))
        create = ui.RoundedButton(actions, text="＋  Создать сборку",
                                  height=36, width=176,
                                  command=self._open_create_instance)
        create.pack(side="left")

        self.instances_note = tk.Label(page, text="", bg=ui.BG, fg=ui.MUTED,
                                       font=ui.font(8), anchor="w")
        self.instances_note.grid(row=1, column=0, sticky="w", padx=26,
                                 pady=(0, 10))

        holder, inner, canvas = self._make_scroll(page)
        holder.grid(row=2, column=0, sticky="nsew", padx=26, pady=(0, 18))
        self.instances_list = inner
        self.instances_canvas = canvas
        self._render_instances()
        return page

    def _refresh_home_instance(self) -> None:
        label = getattr(self, "home_instance", None)
        if label is not None:
            name = self._active_instance().get("name") or "Сборка"
            try:
                label.configure(text="Сборка • %s  →" % name)
            except tk.TclError:
                pass
        try:
            self.dir_var.set(str(self._instance_dir()))
        except (tk.TclError, AttributeError):
            pass
        self._update_mods_chip()
        self._update_shader_chip()
        self._update_tools_chip()
        self._update_hero()
        self._refresh_home_cards()

    def _update_hero(self) -> None:
        hero = getattr(self, "hero", None)
        if hero is None:
            return
        instance = self._active_instance()
        name = instance.get("name") or "Сборка"
        version = self.ver_var.get().strip() or "версия не выбрана"
        loader = self._loader_label()
        mods = instances.count_mods(self._mods_dir())
        desc = ("%s   •   %d %s\n"
                "Миры, настройки и моды хранятся в папке этой сборки."
                % (loader, mods, self._mods_word(mods)))
        hero.set_content("СБОРКА • " + name.upper(), "Minecraft " + version,
                         desc)
        button = getattr(self, "play_btn", None)
        if button is not None and not self.busy:
            text = ("ЗАПУСТИТЬ " + version) if version != "версия не выбрана" \
                else "ЗАПУСТИТЬ"
            button.set_text(text)

    def _refresh_home_cards(self) -> None:
        card = getattr(self, "home_mods_card", None)
        if card is None:
            return
        version = self.ver_var.get().strip() or "—"
        mods = instances.count_mods(self._mods_dir())
        fps_count = len(optimization.fps_presets("fabric"))
        fps_card = getattr(self, "home_fps_card", None)
        if fps_card is not None:
            fps_card.set_subtitle(
                "Fabric • %d %s в один клик"
                % (fps_count, "мод" if fps_count == 1 else "модов"))
        if mods:
            card.set_subtitle("%d %s • версия %s"
                              % (mods, self._mods_word(mods), version))
        else:
            card.set_subtitle("Модов пока нет — установите в один клик")
        items = self.cfg.get("instances") or []
        active = self._active_instance().get("name") or "Сборка"
        self.home_instances_card.set_subtitle(
            "Активная: %s • всего %d" % (active, len(items)))
        instance = self._active_instance()
        java_path = self._instance_java(instance)
        java = "Java"
        for label, path in self.java_choices.items():
            if java_path and path == java_path:
                java = label.split(" — ")[0]
                break
        self.home_settings_card.set_subtitle(
            "%s • %d МБ" % (java, self._instance_memory(instance)))
        status = self.status_var.get() or "Готов к запуску"
        if len(status) > 48:
            status = status[:47] + "…"
        self.home_log_card.set_subtitle(status)

    def _render_instances(self) -> None:
        inner = getattr(self, "instances_list", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        items = self.cfg.get("instances") or []
        active_id = self.cfg.get("active_instance")
        for instance in items:
            self._draw_instance_card(inner, instance,
                                     instance.get("id") == active_id)
        note = getattr(self, "instances_note", None)
        if note is not None:
            folder = self._short_text(
                str(self._game_root() / "instances"), 56)
            note.configure(text="Сборок: %d   •   новые сборки хранятся в %s"
                                % (len(items), folder))
        self._refresh_home_instance()

    def _draw_instance_card(self, parent, instance: dict,
                            active: bool) -> None:
        card = ui.Card(parent, height=112, padding=12, bg=ui.BG)
        card.pack(fill="x", pady=(0, 8), padx=2)
        body = card.body
        body.columnconfigure(1, weight=1)

        name = instance.get("name") or "Сборка"
        avatar = ui.Avatar(body, letter=name[:1], size=44, bg=ui.CARD,
                           fill=ui.ACCENT if active else ui.SUBTLE)
        avatar.grid(row=0, column=0, rowspan=3, padx=(0, 12))

        title_row = tk.Frame(body, bg=ui.CARD)
        title_row.grid(row=0, column=1, sticky="w")
        title = tk.Label(title_row, text=name, bg=ui.CARD, fg=ui.FG,
                         font=ui.font(10, "bold"))
        title.pack(side="left")
        if active:
            tk.Label(title_row, text="АКТИВНА", bg=ui.ACCENT,
                     fg=ui.ON_ACCENT, font=ui.font(7, "bold"),
                     padx=6, pady=1).pack(side="left", padx=(8, 0))

        loader = self._instance_loader_label(instance)
        folder = instances.instance_dir(self._game_root(), instance)
        mods = instances.count_mods(folder / "mods")
        meta = tk.Label(body, text="%s   •   %s   •   %d %s"
                        % (instance.get("version") or "—", loader, mods,
                           self._mods_word(mods)),
                        bg=ui.CARD, fg=ui.MUTED, font=ui.font(8), anchor="w")
        meta.grid(row=1, column=1, sticky="w", pady=(2, 0))

        path = tk.Label(body, text=self._short_text(str(folder), 56),
                        bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8), anchor="w")
        path.grid(row=2, column=1, sticky="w", pady=(2, 0))

        side = tk.Frame(body, bg=ui.CARD)
        side.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        play = ui.RoundedButton(
            side, text="▶  Играть", height=34, width=104,
            fill=ui.LAUNCH, hover=ui.LAUNCH_HOVER, fg=ui.ON_LAUNCH,
            bg=ui.CARD, font_=ui.font(8, "bold"),
            command=lambda i=instance: self._play_instance(i))
        play.pack(anchor="e")

        actions = (("Открыть",
                    lambda i=instance: self._open_instance_folder(i)),
                   ("Настроить",
                    lambda i=instance: self._open_instance_settings(i)),
                   ("Экспорт",
                    lambda i=instance: self._export_instance(i)),
                   ("Копировать",
                    lambda i=instance: self._copy_instance(i)),
                   ("Переименовать",
                    lambda i=instance: self._rename_instance(i)),
                   ("Удалить",
                    lambda i=instance: self._delete_instance(i)))
        for row_index, row_actions in enumerate((actions[:3], actions[3:])):
            links = tk.Frame(side, bg=ui.CARD)
            links.pack(anchor="e", pady=(7 if row_index == 0 else 3, 0))
            for index, (text, callback) in enumerate(row_actions):
                link = tk.Label(links, text=text, bg=ui.CARD,
                                fg=ui.DANGER if text == "Удалить" else ui.MUTED,
                                font=ui.font(8), cursor="hand2")
                link.pack(side="left", padx=(0 if index == 0 else 10, 0))
                link.bind("<Button-1>", lambda _e, cb=callback: cb())

        for widget in (card, body, avatar, title_row, title, meta, path):
            widget.bind("<Button-1>",
                        lambda _e, i=instance: self._activate_instance(
                            i.get("id") or ""),
                        add="+")
            try:
                widget.configure(cursor="hand2")
            except tk.TclError:
                pass
        self._bind_wheel_tree(card, self.instances_canvas)

    def _activate_instance(self, instance_id: str) -> None:
        if not instance_id:
            return
        if self.busy:
            messagebox.showinfo("Сборки", "Дождитесь завершения запуска игры.")
            return
        if self.cfg.get("active_instance") == instance_id:
            return
        self._save_config()
        instance = instances.set_active(self.cfg, instance_id)
        if instance is None:
            return
        self._apply_instance_state(instance)
        self.ver_var.set(str(instance.get("version") or ""))
        self._save_config()
        self._reset_mods_cache()
        self._reset_shaders_cache()
        self._reset_tools_cache()
        self._reload_versions()
        self._update_chip()
        self._update_info()
        self._probe_version()
        self._render_instances()
        if self.current_screen == "mods":
            self._on_mods_open()
        elif self.current_screen == "shaders":
            self._on_shaders_open()
        elif self.current_screen == "tools":
            self._on_tools_open()
        self._set_status("Сборка: %s" % (instance.get("name") or ""))

    def _play_instance(self, instance: dict) -> None:
        if self.busy:
            return
        if self.cfg.get("active_instance") != instance.get("id"):
            self._activate_instance(instance.get("id") or "")
        self._show("home")
        self._start_game()

    def _open_instance_folder(self, instance: dict) -> None:
        path = instances.instance_dir(self._game_root(), instance)
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    def _rename_instance(self, instance: dict) -> None:
        name = self._ask_text("Переименовать сборку", "Новое название:",
                              instance.get("name") or "")
        if name is None:
            return
        try:
            instances.rename(self.cfg, instance.get("id") or "", name)
        except ValueError as exc:
            messagebox.showerror("Сборки", str(exc))
            return
        self._save_config()
        self._render_instances()
        self._update_chip()
        self._set_status("Сборка переименована")

    def _default_copy_name(self, name: str) -> str:
        existing = {str(item.get("name") or "").casefold()
                    for item in (self.cfg.get("instances") or [])}
        base = (name or "Сборка").strip() or "Сборка"
        for number in range(1, 100):
            suffix = " (копия)" if number == 1 else " (копия %d)" % number
            candidate = base[:40 - len(suffix)].rstrip() + suffix
            if candidate.casefold() not in existing:
                return candidate
        return base[:32] + " (копия)"

    def _copy_instance(self, instance: dict) -> None:
        if self.busy:
            messagebox.showinfo("Сборки", "Дождитесь завершения запуска игры.")
            return
        self._save_config()
        version = str(instance.get("version") or "")
        source_loader = instances.loader_of(instance)
        try:
            loader_index = LOADER_ORDER.index(source_loader)
        except ValueError:
            loader_index = 0

        dialog = tk.Toplevel(self)
        dialog.title("Копировать сборку")
        dialog.configure(bg=ui.BG)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        pad = tk.Frame(dialog, bg=ui.BG, padx=26, pady=22)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="Копировать сборку", bg=ui.BG, fg=ui.FG,
                 font=ui.font(14, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="«%s»   •   Minecraft %s"
                 % (instance.get("name") or "Сборка", version or "—"),
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).grid(
            row=1, column=0, sticky="w", pady=(2, 16))

        tk.Label(pad, text="Название новой сборки", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=2, column=0, sticky="w")
        name_var = tk.StringVar(
            value=self._default_copy_name(instance.get("name") or ""))
        name_entry = ttk.Entry(pad, textvariable=name_var, font=ui.font(10))
        name_entry.grid(row=3, column=0, sticky="ew", pady=(4, 12), ipady=2)
        name_entry.focus_set()
        name_entry.select_range(0, "end")

        tk.Label(pad, text="Загрузчик", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=4, column=0, sticky="w")
        loader_var = tk.StringVar(
            value=LOADER_CHOICES[loader_index]
            if loader_index < len(LOADER_CHOICES) else LOADER_CHOICES[0])
        loader_combo = ttk.Combobox(
            pad, textvariable=loader_var, state="readonly",
            values=LOADER_CHOICES, font=ui.font(10))
        loader_combo.grid(row=5, column=0, sticky="ew", pady=(4, 12),
                          ipady=2)

        def current_loader_key() -> str:
            label = loader_var.get()
            return (LOADER_ORDER[LOADER_CHOICES.index(label)]
                    if label in LOADER_CHOICES else "vanilla")

        picker = self._attach_loader_version_picker(
            pad, 6, current_loader_key, lambda: version,
            initial_version=(instances.loader_version_of(instance)
                             if source_loader != "vanilla" else ""))
        loader_combo.bind("<<ComboboxSelected>>",
                          lambda _e: picker["refresh"](reset=True))
        picker["refresh"]()

        copy_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            pad, text="Скопировать моды, миры и настройки сборки",
            variable=copy_var, bg=ui.BG, fg=ui.FG,
            selectcolor=ui.CARD_SOFT, activebackground=ui.BG,
            activeforeground=ui.FG, font=ui.font(9),
            highlightthickness=0, bd=0, anchor="w").grid(
            row=7, column=0, sticky="w", pady=(0, 8))

        buttons = tk.Frame(pad, bg=ui.BG)
        buttons.grid(row=8, column=0, sticky="e", pady=(10, 0))

        def submit() -> None:
            loader_key = current_loader_key()
            loader_version = (picker["get"]()
                              if loader_key != "vanilla" else "")
            try:
                created = instances.copy_instance(
                    self.cfg, self._game_root(), instance.get("id") or "",
                    name_var.get(), loader=loader_key,
                    loader_version=loader_version,
                    copy_files=bool(copy_var.get()))
            except ValueError as exc:
                messagebox.showerror("Сборки", str(exc), parent=dialog)
                return
            except OSError as exc:
                messagebox.showerror(
                    "Сборки", "Не удалось скопировать папку сборки:\n%s" % exc,
                    parent=dialog)
                return
            dialog.destroy()
            self.ver_var.set(str(created.get("version") or ""))
            self._apply_instance_state(created)
            self._save_config()
            self._reset_mods_cache()
            self._reset_shaders_cache()
            self._reset_tools_cache()
            self._reload_versions()
            self._update_chip()
            self._update_info()
            self._probe_version()
            self._render_instances()
            self._show("instances")
            self._set_status("Сборка «%s» скопирована"
                             % (created.get("name") or ""), ui.SUCCESS)

        ui.RoundedButton(buttons, text="Отмена", height=36, width=110,
                         bg=ui.BG, fill=ui.CARD_SOFT, hover=ui.CARD_HOVER,
                         fg=ui.FG, font_=ui.font(9, "bold"),
                         command=dialog.destroy).pack(side="left",
                                                      padx=(0, 8))
        ui.RoundedButton(buttons, text="Копировать", height=36, width=130,
                         bg=ui.BG, command=submit).pack(side="left")

        dialog.bind("<Return>", lambda _e: submit())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = max(420, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("+%d+%d" % (x, y))
        ui.dark_titlebar(dialog)

    def _export_active_instance(self) -> None:
        instance = self._active_instance()
        if not instance:
            messagebox.showinfo("Экспорт сборки",
                                "Сначала выберите или создайте сборку.")
            return
        self._export_instance(instance)

    def _ask_export_options(self, instance: dict):
        """Диалог выбора дополнительных папок для overrides .mrpack."""
        folder = instances.instance_dir(self._game_root(), instance)
        dialog = tk.Toplevel(self)
        dialog.title("Экспорт сборки")
        dialog.configure(bg=ui.BG)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        pad = tk.Frame(dialog, bg=ui.BG, padx=24, pady=20)
        pad.pack(fill="both", expand=True)
        tk.Label(pad, text="Экспорт в .mrpack", bg=ui.BG, fg=ui.FG,
                 font=ui.font(13, "bold")).pack(anchor="w")
        tk.Label(pad, text="Моды и config/options.txt попадут в архив всегда. "
                           "Дополнительно можно включить:",
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(9),
                 wraplength=360, justify="left").pack(anchor="w", pady=(4, 12))
        options = (
            ("saves", "Миры (saves)"),
            ("resourcepacks", "Ресурспаки (resourcepacks)"),
            ("shaderpacks", "Шейдерпаки (shaderpacks)"),
        )
        vars_map = {}
        for key, label in options:
            source = folder / key
            count = sum(1 for path in source.rglob("*") if path.is_file()) \
                if source.is_dir() else 0
            var = tk.BooleanVar(value=False)
            vars_map[key] = var
            state = "normal" if count else "disabled"
            tk.Checkbutton(
                pad, text="%s — файлов: %d" % (label, count),
                variable=var, state=state, bg=ui.BG, fg=ui.FG,
                disabledforeground=ui.SUBTLE, selectcolor=ui.CARD_SOFT,
                activebackground=ui.BG, activeforeground=ui.FG,
                font=ui.font(9), highlightthickness=0, bd=0,
                anchor="w").pack(anchor="w", pady=(0, 6))
        result = {"value": None}

        def submit():
            result["value"] = {key for key, var in vars_map.items()
                               if var.get()}
            dialog.destroy()

        buttons = tk.Frame(pad, bg=ui.BG)
        buttons.pack(anchor="e", pady=(14, 0))
        ui.RoundedButton(buttons, text="Отмена", height=34, width=104,
                         bg=ui.BG, fill=ui.CARD_SOFT, hover=ui.CARD_HOVER,
                         fg=ui.FG, font_=ui.font(9, "bold"),
                         command=dialog.destroy).pack(side="left",
                                                      padx=(0, 8))
        ui.RoundedButton(buttons, text="Далее…", height=34, width=120,
                         bg=ui.BG, command=submit).pack(side="left")
        dialog.bind("<Return>", lambda _e: submit())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = max(400, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("+%d+%d" % (x, y))
        ui.dark_titlebar(dialog)
        self.wait_window(dialog)
        return result["value"]

    def _export_instance(self, instance: dict) -> None:
        if self.busy or self._export_busy or self._mrpack_busy:
            messagebox.showinfo("Экспорт сборки",
                                "Дождитесь завершения текущей операции.")
            return
        name = instance.get("name") or "instance"
        include = self._ask_export_options(instance)
        if include is None:
            return
        safe = re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "instance"
        dest = filedialog.asksaveasfilename(
            title="Экспорт сборки в .mrpack", defaultextension=".mrpack",
            initialfile=safe + ".mrpack",
            filetypes=[("Modrinth modpack", "*.mrpack"),
                       ("Все файлы", "*.*")])
        if not dest:
            return
        folder = instances.instance_dir(self._game_root(), instance)
        loader = instances.loader_of(instance)
        loader_version = instances.loader_version_of(instance)
        self._export_busy = True
        self.progress.set(0)
        self.percent_var.set("0%")
        self._set_status("Экспортирую «%s»…" % name)
        extra_note = ", ".join(sorted(include)) if include else "нет"
        self._log("Экспорт сборки «%s» в %s (доп. папки: %s)"
                  % (name, dest, extra_note))
        include_tuple = tuple(sorted(include))

        def work():
            try:
                result = mrpack.export_pack(
                    name, instance.get("version") or "", loader,
                    loader_version, folder, dest,
                    progress=lambda done, total, text: self.q.put(
                        ("export_progress", (done, total, text))),
                    log=lambda line: self.q.put(("log", line)),
                    include=include_tuple)
                self.q.put(("export_done", result))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("export_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _open_instance_settings(self, instance: dict) -> None:
        if self.busy:
            messagebox.showinfo("Сборки", "Дождитесь завершения запуска игры.")
            return
        folder = instances.instance_dir(self._game_root(), instance)
        options = game_settings.read(folder)
        dialog = tk.Toplevel(self)
        dialog.title("Настройки сборки")
        dialog.configure(bg=ui.BG)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        pad = tk.Frame(dialog, bg=ui.BG, padx=26, pady=20)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="Настройки сборки", bg=ui.BG, fg=ui.FG,
                 font=ui.font(14, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="«%s»   •   Minecraft %s"
                 % (instance.get("name") or "Сборка",
                    instance.get("version") or "—"),
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).grid(
            row=1, column=0, sticky="w", pady=(2, 14))

        # --- память и Java -------------------------------------------------
        mem_frame = tk.Frame(pad, bg=ui.BG)
        mem_frame.grid(row=2, column=0, sticky="ew")
        mem_frame.columnconfigure(1, weight=1)
        tk.Label(mem_frame, text="Память", bg=ui.BG, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        shared_var = tk.BooleanVar(
            value=not bool(instance.get("memory_mb")))
        mem_var = tk.DoubleVar(value=self._instance_memory(instance))
        mem_label = tk.Label(mem_frame, text="%d МБ" % int(mem_var.get()),
                             bg=ui.BG, fg=ui.MUTED, font=ui.font(9), width=9)
        mem_label.grid(row=0, column=2, sticky="e")

        def on_mem(value):
            try:
                mem_label.configure(text="%d МБ" % int(float(value)))
            except (ValueError, tk.TclError):
                pass

        slider = ui.Slider(mem_frame, from_=1024, to=16384, step=256,
                           variable=mem_var, command=on_mem, bg=ui.BG)
        slider.grid(row=1, column=0, columnspan=3, sticky="ew",
                    pady=(2, 4))
        tk.Checkbutton(
            mem_frame, text="Использовать память из общих настроек",
            variable=shared_var, bg=ui.BG, fg=ui.MUTED,
            selectcolor=ui.CARD_SOFT, activebackground=ui.BG,
            activeforeground=ui.FG, font=ui.font(8),
            highlightthickness=0, bd=0).grid(row=2, column=0, columnspan=3,
                                             sticky="w")

        java_frame = tk.Frame(pad, bg=ui.BG)
        java_frame.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        java_frame.columnconfigure(0, weight=1)
        tk.Label(java_frame, text="Java", bg=ui.BG, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        default_java = "Как в общих настройках"
        java_labels = [default_java] + list(self.java_choices)
        current_java = str(instance.get("java_path") or "")
        chosen_java = default_java
        for label, path in self.java_choices.items():
            if current_java and os.path.normcase(path) == \
                    os.path.normcase(current_java):
                chosen_java = label
                break
        java_var = tk.StringVar(value=chosen_java)
        ttk.Combobox(java_frame, textvariable=java_var,
                     values=java_labels, state="readonly",
                     font=ui.font(9)).grid(row=1, column=0, sticky="ew",
                                           ipady=2)

        jvm_frame = tk.Frame(pad, bg=ui.BG)
        jvm_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        jvm_frame.columnconfigure(0, weight=1)
        tk.Label(jvm_frame, text="Дополнительные JVM-аргументы", bg=ui.BG,
                 fg=ui.FG, font=ui.font(10, "bold")).grid(row=0, column=0,
                                                          sticky="w")
        jvm_var = tk.StringVar(value=str(instance.get("jvm_args") or ""))
        ttk.Entry(jvm_frame, textvariable=jvm_var,
                  font=ui.font(9)).grid(row=1, column=0, sticky="ew",
                                        pady=(4, 0), ipady=2)
        tk.Label(jvm_frame, text="Например: -XX:+UseG1GC -XX:MaxGCPauseMillis=50",
                 bg=ui.BG, fg=ui.SUBTLE, font=ui.font(8)).grid(
            row=2, column=0, sticky="w", pady=(2, 0))

        # --- графика -------------------------------------------------------
        tk.Label(pad, text="Графика", bg=ui.BG, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=5, column=0, sticky="w",
                                                pady=(14, 2))
        grid = tk.Frame(pad, bg=ui.BG)
        grid.grid(row=6, column=0, sticky="ew")
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        def add_field(row, col, label, widget):
            tk.Label(grid, text=label, bg=ui.BG, fg=ui.MUTED,
                     font=ui.font(8)).grid(row=row, column=col, sticky="w",
                                           padx=(0 if col == 0 else 12, 6))
            widget.grid(row=row, column=col + 1, sticky="ew", pady=3)

        def combo(row, col, label, values, current):
            values = [str(item) for item in values]
            current = str(current)
            if current not in values:
                values.append(current)
            var = tk.StringVar(value=current)
            box = ttk.Combobox(grid, textvariable=var, values=values,
                               state="readonly", width=8, font=ui.font(9))
            add_field(row, col, label, box)
            return var

        current_rd = game_settings.as_int(options.get("renderDistance"), 12)
        current_sd = game_settings.as_int(
            options.get("simulationDistance"), 12)
        rd_var = combo(0, 0, "Дальность прорисовки",
                       ["4", "6", "8", "10", "12", "16", "20", "24", "32"],
                       current_rd)
        sd_var = combo(0, 2, "Дальность симуляции",
                       ["4", "6", "8", "10", "12", "16", "20", "24", "32"],
                       current_sd)

        current_fps = game_settings.as_int(options.get("maxFps"), 120)
        fps_var = combo(1, 0, "Лимит FPS",
                        ["30", "60", "75", "120", "144", "240", "260"],
                        current_fps)
        vsync_var = tk.BooleanVar(
            value=game_settings.as_bool(options.get("enableVsync")))
        add_field(1, 2, "VSync", tk.Checkbutton(
            grid, text="включён", variable=vsync_var, bg=ui.BG, fg=ui.FG,
            selectcolor=ui.CARD_SOFT, activebackground=ui.BG,
            activeforeground=ui.FG, font=ui.font(9),
            highlightthickness=0, bd=0))

        graphics_values = [("Быстрая", 0), ("Красивая", 1),
                           ("Превосходная", 2)]
        current_graphics = game_settings.as_int(options.get("graphicsMode"), 1)
        current_graphics = next((name for name, value in graphics_values
                                 if value == current_graphics), "Красивая")
        graphics_var = combo(2, 0, "Графика",
                             [name for name, _v in graphics_values],
                             current_graphics)
        particles_values = [("Все", 0), ("Меньше", 1), ("Минимум", 2)]
        current_particles = game_settings.as_int(options.get("particles"), 0)
        current_particles = next((name for name, value in particles_values
                                  if value == current_particles), "Все")
        particles_var = combo(2, 2, "Частицы",
                              [name for name, _v in particles_values],
                              current_particles)

        clouds_var = tk.BooleanVar(
            value=game_settings.as_bool(options.get("renderClouds")))
        add_field(3, 0, "Облака", tk.Checkbutton(
            grid, text="показывать", variable=clouds_var, bg=ui.BG, fg=ui.FG,
            selectcolor=ui.CARD_SOFT, activebackground=ui.BG,
            activeforeground=ui.FG, font=ui.font(9),
            highlightthickness=0, bd=0))
        entity_var = combo(3, 2, "Дальность сущностей",
                           ["0.5", "0.75", "1.0", "1.25", "1.5"],
                           game_settings.as_float(
                               options.get("entityDistanceScaling"), 1.0))
        mipmap_var = combo(4, 0, "Детализация текстур",
                           ["0", "1", "2", "3", "4"],
                           game_settings.as_int(options.get("mipmapLevels"), 4))

        # --- кнопки --------------------------------------------------------
        buttons = tk.Frame(pad, bg=ui.BG)
        buttons.grid(row=7, column=0, sticky="ew", pady=(16, 0))
        buttons.columnconfigure(0, weight=1)

        def reset_defaults():
            shared_var.set(True)
            java_var.set(default_java)
            jvm_var.set("")

        reset = tk.Label(buttons, text="Сбросить память и Java", bg=ui.BG,
                         fg=ui.MUTED, font=ui.font(8), cursor="hand2")
        reset.grid(row=0, column=0, sticky="w")
        reset.bind("<Button-1>", lambda _e: reset_defaults())

        def submit():
            if shared_var.get():
                instance.pop("memory_mb", None)
            else:
                instance["memory_mb"] = max(1024, int(round(mem_var.get())))
            selected_java = java_var.get() or default_java
            if selected_java != default_java:
                instance["java_path"] = self.java_choices.get(selected_java, "")
            else:
                instance.pop("java_path", None)
            args = jvm_var.get().strip()
            if args:
                instance["jvm_args"] = args
            else:
                instance.pop("jvm_args", None)
            graphics_map = {name: value for name, value in graphics_values}
            particles_map = {name: value for name, value in particles_values}
            updates = {
                "renderDistance": str(int(rd_var.get())),
                "simulationDistance": str(int(sd_var.get())),
                "maxFps": str(int(fps_var.get())),
                "enableVsync": "true" if vsync_var.get() else "false",
                "graphicsMode": str(graphics_map.get(graphics_var.get(), 1)),
                "particles": str(particles_map.get(particles_var.get(), 0)),
                "renderClouds": '"true"' if clouds_var.get() else '"false"',
                "entityDistanceScaling": str(entity_var.get()),
                "mipmapLevels": str(int(mipmap_var.get())),
            }
            try:
                game_settings.write(folder, updates)
            except OSError as exc:
                messagebox.showerror(
                    "Настройки сборки",
                    "Не удалось записать options.txt:\n%s" % exc,
                    parent=dialog)
                return
            self._save_config()
            self._render_instances()
            self._refresh_home_cards()
            dialog.destroy()
            self._set_status("Настройки сборки сохранены", ui.SUCCESS)
            self._log("Сборка «%s»: память %s, Java %s, графика обновлены"
                      % (instance.get("name") or "",
                         "общая" if shared_var.get() else
                         "%d МБ" % int(instance.get("memory_mb") or 0),
                         selected_java))

        cancel = ui.RoundedButton(
            buttons, text="Отмена", height=34, width=104, bg=ui.BG,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(9, "bold"), command=dialog.destroy)
        cancel.grid(row=0, column=1, padx=(8, 8))
        save = ui.RoundedButton(buttons, text="Сохранить", height=34,
                                width=124, bg=ui.BG, command=submit)
        save.grid(row=0, column=2)

        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = max(600, dialog.winfo_reqwidth())
        height = dialog.winfo_reqheight()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("%dx%d+%d+%d" % (width, height, x, y))
        ui.dark_titlebar(dialog)

    def _ask_text(self, title: str, prompt: str, initial: str = ""):
        """Небольшое модальное окно ввода в стиле лаунчера."""
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.configure(bg=ui.BG)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        pad = tk.Frame(dialog, bg=ui.BG, padx=24, pady=20)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)
        tk.Label(pad, text=prompt, bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=0, column=0, sticky="w")
        value = tk.StringVar(value=initial)
        entry = ttk.Entry(pad, textvariable=value, font=ui.font(10))
        entry.grid(row=1, column=0, sticky="ew", pady=(6, 16), ipady=2)
        entry.focus_set()
        entry.select_range(0, "end")

        result = {"value": None}

        def submit():
            result["value"] = value.get()
            dialog.destroy()

        buttons = tk.Frame(pad, bg=ui.BG)
        buttons.grid(row=2, column=0, sticky="e")
        ui.RoundedButton(buttons, text="Отмена", height=34, width=104, bg=ui.BG,
                         fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
                         font_=ui.font(9, "bold"),
                         command=dialog.destroy).pack(side="left", padx=(0, 8))
        ui.RoundedButton(buttons, text="Сохранить", height=34, width=124,
                         bg=ui.BG, command=submit).pack(side="left")
        dialog.bind("<Return>", lambda _e: submit())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = dialog.winfo_reqwidth()
        height = dialog.winfo_reqheight()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("+%d+%d" % (x, y))
        ui.dark_titlebar(dialog)
        self.wait_window(dialog)
        return result["value"]

    def _delete_instance(self, instance: dict) -> None:
        if self.busy:
            messagebox.showinfo("Сборки", "Дождитесь завершения запуска игры.")
            return
        if self.proc is not None and self.proc.poll() is None:
            messagebox.showinfo("Сборки", "Сначала закройте запущенную игру.")
            return
        if instance.get("id") == instances.DEFAULT_ID:
            messagebox.showinfo(
                "Сборки", "Основную сборку удалить нельзя — её папка общая "
                          "с игрой.")
            return
        name = instance.get("name") or ""
        if not messagebox.askyesno("Удалить сборку", "Удалить «%s»?" % name):
            return
        folder = instances.instance_dir(self._game_root(), instance)
        delete_files = messagebox.askyesno(
            "Файлы сборки",
            "Удалить также папку с модами, мирами и настройками?\n\n%s\n\n"
            "«Нет» — сборка исчезнет из лаунчера, файлы останутся."
            % self._short_text(str(folder), 68))
        was_active = self.cfg.get("active_instance") == instance.get("id")
        try:
            instances.remove(self.cfg, self._game_root(),
                             instance.get("id") or "", delete_files)
        except ValueError as exc:
            messagebox.showerror("Сборки", str(exc))
            return
        if was_active:
            fallback = instances.active(self.cfg)
            if fallback is not None:
                self.ver_var.set(str(fallback.get("version") or ""))
                self._apply_instance_state(fallback)
        self._save_config()
        if was_active:
            self._reset_mods_cache()
            self._reload_versions()
        self._update_chip()
        self._update_info()
        if was_active:
            self._probe_version()
            if self.current_screen == "mods":
                self._on_mods_open()
        self._render_instances()
        self._set_status("Сборка удалена")

    def _attach_loader_version_picker(self, parent, row, loader_getter,
                                      version_getter, initial_version=""):
        """Поле ручного выбора версии загрузчика (список — из метаданных core)."""
        auto_label = "Авто (последняя стабильная)"
        frame = tk.Frame(parent, bg=ui.BG)
        frame.grid(row=row, column=0, sticky="ew", pady=(0, 12))
        frame.columnconfigure(0, weight=1)
        tk.Label(frame, text="Версия загрузчика", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=0, column=0, sticky="w")
        var = tk.StringVar(value=initial_version or auto_label)
        combo = ttk.Combobox(frame, textvariable=var, state="readonly",
                             values=[auto_label], font=ui.font(10))
        combo.grid(row=1, column=0, sticky="ew", pady=(4, 0), ipady=2)
        note = tk.Label(frame, text="", bg=ui.BG, fg=ui.SUBTLE,
                        font=ui.font(8), anchor="w")
        note.grid(row=2, column=0, sticky="w", pady=(3, 0))
        state = {"seq": 0, "key": None, "selected": initial_version or "",
                 "frame": frame, "var": var, "combo": combo, "note": note}

        def selected_version() -> str:
            value = var.get()
            return "" if value == auto_label else value

        def refresh(reset: bool = False) -> None:
            loader = loader_getter()
            version = version_getter().strip()
            if reset:
                state["selected"] = ""
                var.set(auto_label)
            if loader == "vanilla" or not version:
                state["key"] = None
                try:
                    frame.grid_remove()
                except tk.TclError:
                    pass
                return
            try:
                frame.grid()
            except tk.TclError:
                pass
            key = (loader, version)
            if key == state["key"]:
                return
            state["key"] = key
            self._loader_version_seq += 1
            seq = self._loader_version_seq
            state["seq"] = seq
            self._loader_pickers[seq] = state
            selected = state["selected"]
            var.set(selected or auto_label)
            combo.configure(values=[auto_label] + ([selected] if selected else []))
            note.configure(text="Загружаю список версий…")

            def work() -> None:
                try:
                    launcher = core.MinecraftLauncher(
                        Path(self.cfg.get("game_dir") or DEFAULT_GAME_DIR))
                    values = launcher.loader_versions(loader, version)
                    self.q.put(("loader_versions",
                                (seq, loader, version, values, "")))
                except Exception as exc:  # noqa: BLE001
                    self.q.put(("loader_versions",
                                (seq, loader, version, [], str(exc))))

            threading.Thread(target=work, daemon=True).start()

        def on_pick(_event=None) -> None:
            state["selected"] = selected_version()

        combo.bind("<<ComboboxSelected>>", on_pick)
        return {"refresh": refresh, "get": selected_version, "state": state,
                "frame": frame}

    def _apply_loader_versions(self, seq: int, loader: str, version: str,
                               values, error: str) -> None:
        state = self._loader_pickers.pop(seq, None)
        if state is None:
            return
        try:
            frame = state["frame"]
            if not frame.winfo_exists():
                return
            auto_label = "Авто (последняя стабильная)"
            selected = state["selected"]
            vals = [str(value) for value in (values or []) if value]
            if selected and selected not in vals:
                vals.insert(0, selected)
            state["combo"].configure(values=[auto_label] + vals)
            state["var"].set(selected or auto_label)
            if error:
                state["note"].configure(
                    text="Список версий не загружен — можно оставить «Авто»")
            elif vals:
                state["note"].configure(text="Доступно версий: %d" % len(vals))
            else:
                state["note"].configure(
                    text="Для этой версии Minecraft загрузчик не найден")
        except tk.TclError:
            pass

    def _open_create_instance(self) -> None:
        if self.busy:
            messagebox.showinfo("Сборки", "Дождитесь завершения запуска игры.")
            return
        versions = list(self.ver_combo.cget("values") or ()) or list(self.versions)
        if not versions:
            messagebox.showinfo(
                "Сборки", "Список версий ещё загружается. Попробуйте через "
                          "несколько секунд.")
            return
        self._save_config()

        dialog = tk.Toplevel(self)
        dialog.title("Новая сборка")
        dialog.configure(bg=ui.BG)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        pad = tk.Frame(dialog, bg=ui.BG, padx=26, pady=22)
        pad.pack(fill="both", expand=True)
        pad.columnconfigure(0, weight=1)

        tk.Label(pad, text="Создать сборку", bg=ui.BG, fg=ui.FG,
                 font=ui.font(14, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(pad, text="Отдельная папка для модов, миров и настроек",
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).grid(
            row=1, column=0, sticky="w", pady=(2, 16))

        tk.Label(pad, text="Название", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=2, column=0, sticky="w")
        name_var = tk.StringVar()
        name_entry = ttk.Entry(pad, textvariable=name_var, font=ui.font(10))
        name_entry.grid(row=3, column=0, sticky="ew", pady=(4, 12), ipady=2)
        name_entry.focus_set()

        tk.Label(pad, text="Версия Minecraft", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=4, column=0, sticky="w")
        current = self.ver_var.get()
        version_var = tk.StringVar(
            value=current if current in versions else versions[0])
        combo = ttk.Combobox(pad, textvariable=version_var, state="readonly",
                             values=versions, font=ui.font(10))
        combo.grid(row=5, column=0, sticky="ew", pady=(4, 12), ipady=2)

        tk.Label(pad, text="Загрузчик", bg=ui.BG, fg=ui.MUTED,
                 font=ui.font(9)).grid(row=6, column=0, sticky="w")
        loader_var = tk.StringVar(value=self.loader_var.get())
        loader_combo = ttk.Combobox(
            pad, textvariable=loader_var, state="readonly",
            values=LOADER_CHOICES, font=ui.font(10))
        loader_combo.grid(row=7, column=0, sticky="ew", pady=(4, 12),
                          ipady=2)

        def current_loader_key() -> str:
            label = loader_var.get()
            return (LOADER_ORDER[LOADER_CHOICES.index(label)]
                    if label in LOADER_CHOICES else "vanilla")

        picker = self._attach_loader_version_picker(
            pad, 8, current_loader_key, lambda: version_var.get(),
            initial_version=(self.loader_version
                             if self.loader != "vanilla" else ""))
        loader_combo.bind("<<ComboboxSelected>>",
                          lambda _e: picker["refresh"](reset=True))
        combo.bind("<<ComboboxSelected>>",
                   lambda _e: picker["refresh"](reset=True))
        picker["refresh"]()

        tk.Label(pad, text="Папка: " + self._short_text(
            str(self._game_root() / "instances"), 52),
            bg=ui.BG, fg=ui.SUBTLE, font=ui.font(8)).grid(
            row=9, column=0, sticky="w", pady=(4, 0))

        buttons = tk.Frame(pad, bg=ui.BG)
        buttons.grid(row=10, column=0, sticky="e", pady=(16, 0))

        def submit():
            loader_key = current_loader_key()
            loader_version = (picker["get"]()
                              if loader_key != "vanilla" else "")
            try:
                instance = instances.create(
                    self.cfg, self._game_root(), name_var.get(),
                    version_var.get(), loader_key, loader_version)
            except ValueError as exc:
                messagebox.showerror("Сборки", str(exc), parent=dialog)
                return
            except OSError as exc:
                messagebox.showerror(
                    "Сборки", "Не удалось создать папку сборки:\n%s" % exc,
                    parent=dialog)
                return
            dialog.destroy()
            self.ver_var.set(str(instance.get("version") or ""))
            self._apply_instance_state(instance)
            self._save_config()
            self._reset_mods_cache()
            self._reload_versions()
            self._update_chip()
            self._update_info()
            self._probe_version()
            self._render_instances()
            self._show("instances")
            self._set_status("Сборка «%s» создана" % instance.get("name", ""))

        cancel = ui.RoundedButton(
            buttons, text="Отмена", height=36, width=110, bg=ui.BG,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(9, "bold"), command=dialog.destroy)
        cancel.pack(side="left", padx=(0, 8))
        confirm = ui.RoundedButton(buttons, text="Создать", height=36,
                                   width=120, bg=ui.BG, command=submit)
        confirm.pack(side="left")

        dialog.bind("<Return>", lambda _e: submit())
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = dialog.winfo_reqwidth()
        height = dialog.winfo_reqheight()
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("+%d+%d" % (x, y))
        ui.dark_titlebar(dialog)

    # ----------------------------------------------------------------- mods --
    def _build_mods(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        header = self._page_header(
            page, "Моды", "Поиск и установка модов: Modrinth и CurseForge")
        chip = tk.Frame(header, bg=ui.CARD, padx=12, pady=8)
        chip.grid(row=0, column=1, sticky="e")
        self.mods_chip = tk.Label(chip, text="", bg=ui.CARD, fg=ui.MUTED,
                                  font=ui.font(9))
        self.mods_chip.pack(anchor="e")

        body = tk.Frame(page, bg=ui.BG)
        body.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 18))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        rail = tk.Frame(body, bg=ui.BG, width=144)
        rail.grid(row=0, column=0, sticky="ns")
        rail.pack_propagate(False)
        tk.Label(rail, text="ИСТОЧНИК", bg=ui.BG, fg=ui.SUBTLE,
                 font=ui.font(7, "bold"), anchor="w").pack(
            fill="x", padx=4, pady=(2, 8))
        for key, glyph, label, accent in (
                ("modrinth", "M", "Modrinth", "#24b45f"),
                ("curseforge", "C", "CurseForge", "#f16436")):
            tile = ui.SourceTile(rail, glyph, label, accent=accent,
                                 command=lambda k=key: self._select_mod_source(k))
            tile.pack(anchor="w", pady=(0, 6))
            self.mod_source_tiles[key] = tile
        self.mod_source_hint = tk.Label(
            rail, text="", bg=ui.BG, fg=ui.SUBTLE, font=ui.font(7),
            anchor="nw", justify="left", wraplength=134)
        self.mod_source_hint.pack(fill="x", padx=4, pady=(12, 0))
        self.cf_change_btn = tk.Label(
            rail, text="Сменить ключ", bg=ui.BG, fg=ui.ACCENT, font=ui.font(8),
            anchor="w", cursor="hand2")
        self.cf_change_btn.bind("<Button-1>", lambda _e: self._edit_cf_key())

        main = tk.Frame(body, bg=ui.BG)
        main.grid(row=0, column=1, sticky="nsew", padx=(16, 0))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        self.mod_main = main

        self.mod_tabs = ui.TabBar(
            main, (("search", "Поиск Modrinth"),
                   ("installed", "Установленные")),
            self.mod_tab_var, command=self._on_mod_tab, bg=ui.BG)
        self.mod_tabs.grid(row=0, column=0, sticky="w", pady=(0, 10))

        self.mod_toolbar = tk.Frame(main, bg=ui.BG)
        self.mod_toolbar.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.mod_toolbar.columnconfigure(0, weight=1)
        self.mod_entry = ttk.Entry(self.mod_toolbar,
                                   textvariable=self.mod_query_var,
                                   font=ui.font(10))
        self.mod_entry.grid(row=0, column=0, sticky="ew", ipady=3)
        self.mod_entry.bind("<Return>", lambda _e: self._search_mods())
        self.mod_placeholder = tk.Label(
            self.mod_entry, text="Например: Sodium, Iris, Fabric API",
            bg=ui.CARD, fg=ui.MUTED, font=ui.font(9), cursor="xterm")
        self.mod_placeholder.place(x=8, rely=0.5, anchor="w")
        self.mod_placeholder.bind(
            "<Button-1>", lambda _e: self.mod_entry.focus_set())
        self.mod_entry.bind(
            "<FocusIn>", lambda _e: self._update_mod_placeholder(), add="+")
        self.mod_entry.bind(
            "<FocusOut>", lambda _e: self._update_mod_placeholder(), add="+")
        self.mod_query_var.trace_add(
            "write", lambda *_: self._update_mod_placeholder())
        self._update_mod_placeholder()
        ttk.Button(self.mod_toolbar, text="Найти",
                   command=self._search_mods).grid(row=0, column=1,
                                                   padx=(8, 0))
        self.mod_sort = ttk.Combobox(
            self.mod_toolbar, textvariable=self.mod_sort_var,
            state="readonly", width=17, font=ui.font(9),
            values=[label for _key, label in modrinth.SORTS])
        self.mod_sort.grid(row=0, column=2, padx=(8, 0), ipady=2)
        self.mod_sort.bind("<<ComboboxSelected>>",
                           lambda _e: self._search_mods())

        content = tk.Frame(main, bg=ui.BG)
        content.grid(row=2, column=0, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        self.mod_content = content

        self.mod_search_pane = tk.Frame(content, bg=ui.BG)
        self.mod_search_pane.grid(row=0, column=0, sticky="nsew")
        holder, inner, canvas = self._make_scroll(self.mod_search_pane)
        holder.pack(fill="both", expand=True)
        self.mod_results = inner
        self.mod_results_canvas = canvas

        self.mod_installed_pane = tk.Frame(content, bg=ui.BG)
        self.mod_installed_pane.grid(row=0, column=0, sticky="nsew")
        top = tk.Frame(self.mod_installed_pane, bg=ui.BG)
        top.pack(fill="x", pady=(0, 8))
        top.columnconfigure(0, weight=1)
        self.mods_dir_label = tk.Label(top, text="", bg=ui.BG, fg=ui.MUTED,
                                       font=ui.font(8), anchor="w")
        self.mods_dir_label.grid(row=0, column=0, rowspan=2, sticky="w")
        self.mod_check_btn = ttk.Button(
            top, text="Проверить обновления", command=self._check_mod_updates)
        self.mod_check_btn.grid(row=0, column=1, padx=(8, 0))
        ttk.Button(top, text="Открыть папку",
                   command=self._open_mods_folder).grid(row=0, column=2,
                                                        padx=(8, 0))
        self.update_all_btn = ttk.Button(
            top, text="Обновить всё", command=self._update_all_mods)
        self.update_all_btn.grid(row=1, column=1, padx=(8, 8), pady=(4, 0),
                                 sticky="e")
        self.update_all_btn.grid_remove()
        ttk.Button(top, text="Сканировать",
                   command=self._refresh_installed).grid(
            row=1, column=2, padx=(8, 0), pady=(4, 0), sticky="e")
        holder, inner, canvas = self._make_scroll(self.mod_installed_pane)
        holder.pack(fill="both", expand=True)
        self.mod_installed_results = inner
        self.mod_installed_canvas = canvas

        self._render_stored_mods()
        self._show_mod_tab(self.mod_tab_var.get())
        self._update_mod_source_ui()
        self._update_mods_chip()
        return page

    # -------------------------------------------------------------- shaders --
    def _build_shaders(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(3, weight=1)

        header = self._page_header(
            page, "Шейдеры",
            "Шейдерпаки с Modrinth для активной сборки")
        chip = tk.Frame(header, bg=ui.CARD, padx=12, pady=8)
        chip.grid(row=0, column=1, sticky="e")
        self.shader_chip = tk.Label(chip, text="", bg=ui.CARD, fg=ui.MUTED,
                                    font=ui.font(9))
        self.shader_chip.pack(anchor="e")

        self.shader_tabs = ui.TabBar(
            page, (("search", "Поиск Modrinth"),
                   ("installed", "Установленные")),
            self.shader_tab_var, command=self._on_shader_tab, bg=ui.BG)
        self.shader_tabs.grid(row=1, column=0, sticky="w", padx=26,
                              pady=(0, 10))

        toolbar = tk.Frame(page, bg=ui.BG)
        toolbar.grid(row=2, column=0, sticky="ew", padx=26, pady=(0, 10))
        toolbar.columnconfigure(0, weight=1)
        self.shader_entry = ttk.Entry(toolbar,
                                      textvariable=self.shader_query_var,
                                      font=ui.font(10))
        self.shader_entry.grid(row=0, column=0, sticky="ew", ipady=3)
        self.shader_entry.bind("<Return>",
                               lambda _e: self._search_shaders())
        self.shader_placeholder = tk.Label(
            self.shader_entry, text="Например: Complementary, BSL, MakeUp",
            bg=ui.CARD, fg=ui.MUTED, font=ui.font(9), cursor="xterm")
        self.shader_placeholder.place(x=8, rely=0.5, anchor="w")
        self.shader_placeholder.bind(
            "<Button-1>", lambda _e: self.shader_entry.focus_set())
        self.shader_entry.bind(
            "<FocusIn>", lambda _e: self._update_shader_placeholder(), add="+")
        self.shader_entry.bind(
            "<FocusOut>", lambda _e: self._update_shader_placeholder(), add="+")
        self.shader_query_var.trace_add(
            "write", lambda *_: self._update_shader_placeholder())
        self._update_shader_placeholder()
        ttk.Button(toolbar, text="Найти",
                   command=self._search_shaders).grid(row=0, column=1,
                                                      padx=(8, 0))
        self.shader_sort = ttk.Combobox(
            toolbar, textvariable=self.shader_sort_var, state="readonly",
            width=17, font=ui.font(9),
            values=[label for _key, label in modrinth.SORTS])
        self.shader_sort.grid(row=0, column=2, padx=(8, 0), ipady=2)
        self.shader_sort.bind("<<ComboboxSelected>>",
                              lambda _e: self._search_shaders())
        tk.Label(toolbar,
                 text="Для работы шейдеров нужен Iris или Oculus — "
                      "его можно поставить кнопкой во вкладке «Установленные».",
                 bg=ui.BG, fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

        content = tk.Frame(page, bg=ui.BG)
        content.grid(row=3, column=0, sticky="nsew", padx=26, pady=(0, 18))
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)

        self.shader_search_pane = tk.Frame(content, bg=ui.BG)
        self.shader_search_pane.grid(row=0, column=0, sticky="nsew")
        holder, inner, canvas = self._make_scroll(self.shader_search_pane)
        holder.pack(fill="both", expand=True)
        self.shader_results = inner
        self.shader_results_canvas = canvas

        self.shader_installed_pane = tk.Frame(content, bg=ui.BG)
        self.shader_installed_pane.grid(row=0, column=0, sticky="nsew")
        top = tk.Frame(self.shader_installed_pane, bg=ui.BG)
        top.pack(fill="x", pady=(0, 8))
        top.columnconfigure(0, weight=1)
        self.shader_dir_label = tk.Label(top, text="", bg=ui.BG, fg=ui.MUTED,
                                         font=ui.font(8), anchor="w")
        self.shader_dir_label.grid(row=0, column=0, rowspan=2, sticky="w")
        self.shader_loader_btn = ttk.Button(
            top, text="Установить Iris / Oculus",
            command=self._install_shader_loader)
        self.shader_loader_btn.grid(row=0, column=1, rowspan=2,
                                    padx=(8, 0))
        ttk.Button(top, text="Открыть папку",
                   command=self._open_shaders_folder).grid(
            row=0, column=2, padx=(8, 0))
        ttk.Button(top, text="Сканировать",
                   command=self._refresh_shader_installed).grid(
            row=1, column=2, padx=(8, 0), pady=(4, 0), sticky="e")
        holder, inner, canvas = self._make_scroll(self.shader_installed_pane)
        holder.pack(fill="both", expand=True)
        self.shader_installed_results = inner
        self.shader_installed_canvas = canvas

        self._render_stored_shaders()
        self._show_shader_tab(self.shader_tab_var.get())
        self._update_shader_chip()
        return page

    def _shaders_dir(self) -> Path:
        return shaders.folder(self._instance_dir())

    def _shader_icons_dir(self) -> Path:
        return self._game_root() / "launcher" / "shader_icons"

    def _update_shader_placeholder(self) -> None:
        placeholder = getattr(self, "shader_placeholder", None)
        if placeholder is None:
            return
        try:
            focused = self.focus_get() is self.shader_entry
        except (tk.TclError, KeyError):
            focused = False
        if self.shader_query_var.get() or focused:
            placeholder.place_forget()
        else:
            placeholder.place(x=8, rely=0.5, anchor="w")

    def _update_shader_chip(self) -> None:
        label = getattr(self, "shader_chip", None)
        if label is None:
            return
        version = self.ver_var.get() or "версия не выбрана"
        try:
            label.configure(text="Modrinth • %s • %s"
                                 % (version, self._loader_label()))
        except tk.TclError:
            pass

    def _reset_shaders_cache(self) -> None:
        self.shader_hits = []
        self.shader_offset = 0
        self.shader_total = 0
        self._shader_search_key = None
        self.shader_installed = []
        self._shader_installing = False
        self._destroy_shader_more()
        results = getattr(self, "shader_results", None)
        if results is not None:
            try:
                for child in results.winfo_children():
                    child.destroy()
            except tk.TclError:
                pass

    def _on_shader_tab(self) -> None:
        self._show_shader_tab(self.shader_tab_var.get())

    def _show_shader_tab(self, name: str) -> None:
        if name == "installed":
            self.shader_search_pane.grid_remove()
            self.shader_installed_pane.grid()
            self._refresh_shader_installed()
        else:
            self.shader_installed_pane.grid_remove()
            self.shader_search_pane.grid()

    def _on_shaders_open(self) -> None:
        self._refresh_shader_installed()
        version = self.ver_var.get().strip()
        if not version:
            self._set_status("Сначала выберите версию Minecraft")
            return
        key = version
        if not self.shader_hits or key != self._shader_search_key:
            self._search_shaders()

    def _shader_sort_key(self) -> str:
        label = self.shader_sort_var.get()
        for key, text in modrinth.SORTS:
            if text == label:
                return key
        return "relevance"

    def _search_shaders(self, append: bool = False) -> None:
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия",
                                   "Сначала выберите версию Minecraft")
            return
        query = self.shader_query_var.get().strip()
        offset = self.shader_offset if append else 0
        sort = self._shader_sort_key()
        self.shader_search_seq += 1
        seq = self.shader_search_seq
        if not append:
            self.shader_offset = 0
        self._shader_search_key = version
        self._set_status("Ищу шейдеры на Modrinth…")

        def work():
            try:
                hits, total = modrinth.search(query, version, "", offset, 20,
                                              sort, project_type="shader")
                icons = modrinth.fetch_icons(hits, self._shader_icons_dir())
                self.q.put(("shader_search",
                            (seq, hits, total, icons, append)))
            except modrinth.ModrinthError as exc:
                self.q.put(("shader_search_error", (seq, str(exc))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("shader_search_error",
                            (seq, "Ошибка поиска: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_shader_search(self, seq, hits, total, icons, append) -> None:
        if seq != self.shader_search_seq:
            return
        self.shader_total = total
        self._mod_icons.update(icons)
        if not append:
            self.shader_hits = []
            self._destroy_shader_more()
        self.shader_hits.extend(hits)
        self._draw_shader_rows(hits, icons, append)
        self.shader_offset = len(self.shader_hits)
        self._update_shader_more()
        self._set_status("Найдено шейдеров: %d" % total)

    def _draw_shader_rows(self, hits, icons, append) -> None:
        if not append:
            for child in self.shader_results.winfo_children():
                child.destroy()
            try:
                self.shader_results_canvas.yview_moveto(0)
            except tk.TclError:
                pass
        for hit in hits:
            self._draw_shader_row(hit, icons.get(hit.get("project_id")))

    def _draw_shader_row(self, hit, icon_path) -> None:
        row = ui.Card(self.shader_results, height=106, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)

        slug = hit.get("slug") or hit.get("project_id") or ""
        title_text = hit.get("title") or slug
        icon = None
        if icon_path:
            try:
                image = tk.PhotoImage(file=str(icon_path))
                self._mod_icon_images[slug] = image
                icon = tk.Label(body, image=image, bg=ui.CARD)
            except tk.TclError:
                icon = None
        if icon is None:
            icon = ui.Avatar(body, letter=title_text[:1], size=44,
                             bg=ui.CARD)
        icon.grid(row=0, column=0, rowspan=3, padx=(0, 12))

        tk.Label(body, text=title_text, bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold"), anchor="w").grid(
            row=0, column=1, sticky="w")
        description = tk.Label(body, text=hit.get("description") or "",
                               bg=ui.CARD, fg=ui.MUTED, font=ui.font(8),
                               anchor="w", justify="left", wraplength=420)
        description.grid(row=1, column=1, sticky="w", pady=(2, 0))

        def on_resize(event):
            description.configure(wraplength=max(200, event.width - 280))

            def fit():
                try:
                    row.fit_height()
                except tk.TclError:
                    pass

            row.after_idle(fit)

        row.bind("<Configure>", on_resize, add="+")

        meta_bits = []
        downloads = int(hit.get("downloads") or 0)
        if downloads:
            meta_bits.append("%s загрузок" % self._format_count(downloads))
        if hit.get("author"):
            meta_bits.append(str(hit["author"]))
        categories = [str(item) for item in (hit.get("categories") or [])
                      if item][:2]
        if categories:
            meta_bits.append(", ".join(categories))
        tk.Label(body, text=" • ".join(meta_bits), bg=ui.CARD, fg=ui.SUBTLE,
                 font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))

        button = ui.RoundedButton(
            body, text="Установить", height=34, width=122, bg=ui.CARD,
            command=lambda h=hit: self._install_shader(h))
        button.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        self._bind_wheel_tree(row, self.shader_results_canvas)

    def _destroy_shader_more(self) -> None:
        more = self._shader_more
        self._shader_more = None
        if more is not None:
            try:
                more.destroy()
            except tk.TclError:
                pass

    def _update_shader_more(self) -> None:
        self._destroy_shader_more()
        if self.shader_offset >= self.shader_total or not self.shader_hits:
            return
        self._shader_more = ttk.Button(
            self.shader_results, text="Показать ещё",
            command=lambda: self._search_shaders(True))
        self._shader_more.pack(pady=(2, 12))
        self._bind_wheel_tree(self._shader_more, self.shader_results_canvas)

    def _install_shader(self, hit) -> None:
        if self._shader_installing:
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        self._shader_installing = True
        slug = hit.get("slug") or hit.get("project_id") or ""
        self._set_status("Проверяю «%s»…" % (hit.get("title") or slug))

        def work():
            try:
                plan = shaders.plan(hit["project_id"], version, root=hit)
                self.q.put(("shader_plan", (hit, plan)))
            except modrinth.ModrinthError as exc:
                self.q.put(("shader_error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("shader_error", "Ошибка: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_shader_plan(self, hit, plan: list) -> None:
        if not plan:
            self._shader_installing = False
            self._set_status("У шейдерпака нет файла", ui.DANGER)
            return
        entry = plan[0]
        version = self.ver_var.get().strip()
        shader_dir = self._shaders_dir()
        target = shader_dir / entry["filename"]
        if target.exists() and not messagebox.askyesno(
                "Шейдер установлен",
                "«%s» уже есть в папке шейдеров.\nПереустановить?"
                % entry["filename"]):
            self._shader_installing = False
            return
        self._set_status("Скачиваю «%s»…" % entry["filename"])

        def work():
            try:
                path = shaders.install(hit["project_id"], version,
                                       shader_dir, root=hit,
                                       log=lambda line: self.q.put(
                                           ("log", line)))
                self.q.put(("shader_done", (path, entry["filename"])))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("shader_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_shader_done(self, path, name: str) -> None:
        self._shader_installing = False
        self._log("Установлен шейдерпак: %s" % name)
        self._set_status("Шейдерпак «%s» установлен" % name, ui.SUCCESS)
        self._refresh_shader_installed()

    def _refresh_shader_installed(self) -> None:
        self.shader_installed = shaders.installed(self._shaders_dir())
        self._render_shader_installed()

    def _render_stored_shaders(self) -> None:
        if self.shader_hits:
            self._draw_shader_rows(list(self.shader_hits), self._mod_icons,
                                   False)
            self._update_shader_more()
        if self.shader_installed:
            self._render_shader_installed()

    def _render_shader_installed(self) -> None:
        inner = getattr(self, "shader_installed_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        try:
            self.shader_dir_label.configure(
                text="Папка: " + self._short_text(
                    str(self._shaders_dir()), 74))
        except tk.TclError:
            pass
        if not self.shader_installed:
            tk.Label(inner, text="Шейдерпаков пока нет — найдите их во "
                                 "вкладке «Поиск Modrinth».",
                     bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).pack(
                anchor="w", padx=4, pady=10)
            return
        for shader in self.shader_installed:
            self._draw_shader_installed_row(inner, shader)

    def _draw_shader_installed_row(self, parent, shader: dict) -> None:
        row = ui.Card(parent, height=92, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)

        ui.Avatar(body, letter="✦", size=42, bg=ui.CARD).grid(
            row=0, column=0, rowspan=3, padx=(0, 12))
        tk.Label(body, text=self._short_text(shader["name"], 52), bg=ui.CARD,
                 fg=ui.FG, font=ui.font(10, "bold"), anchor="w").grid(
            row=0, column=1, sticky="w")
        meta = ["%.1f МБ" % (shader["size"] / 1048576.0),
                "включён" if shader["enabled"] else "отключён"]
        tk.Label(body, text=" • ".join(meta), bg=ui.CARD,
                 fg=ui.SUCCESS if shader["enabled"] else ui.MUTED,
                 font=ui.font(8), anchor="w").grid(
            row=1, column=1, sticky="w", pady=(2, 0))
        tk.Label(body, text=self._short_text(shader["filename"], 64),
                 bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))

        actions = tk.Frame(body, bg=ui.CARD)
        actions.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        toggle = ui.RoundedButton(
            actions, text="Отключить" if shader["enabled"] else "Включить",
            height=28, width=104, bg=ui.CARD, fill=ui.CARD_SOFT,
            hover=ui.CARD_HOVER, fg=ui.FG, font_=ui.font(8, "bold"),
            command=lambda s=shader: self._toggle_shader(s))
        toggle.pack(anchor="e", pady=(0, 3))
        delete = tk.Label(actions, text="Удалить", bg=ui.CARD, fg=ui.DANGER,
                          font=ui.font(8), cursor="hand2")
        delete.pack(anchor="e")
        delete.bind("<Button-1>", lambda _e, s=shader: self._delete_shader(s))
        self._bind_wheel_tree(row, self.shader_installed_canvas)

    def _toggle_shader(self, shader: dict) -> None:
        enabled = not shader["enabled"]
        try:
            shaders.set_enabled(shader["path"], enabled)
        except OSError as exc:
            messagebox.showerror("Шейдеры",
                                 "Не удалось переименовать файл:\n%s" % exc)
            return
        self._log(("Включён шейдер: " if enabled else "Отключён шейдер: ")
                  + shader["name"])
        self._set_status("Шейдер %s" % ("включён" if enabled
                                        else "отключён"), ui.SUCCESS)
        self._refresh_shader_installed()

    def _delete_shader(self, shader: dict) -> None:
        if not messagebox.askyesno(
                "Удалить шейдерпак",
                "Удалить «%s»?\nФайл будет удалён из папки shaderpacks."
                % shader["name"]):
            return
        try:
            shaders.remove(shader["path"])
        except OSError as exc:
            messagebox.showerror("Шейдеры",
                                 "Не удалось удалить файл:\n%s" % exc)
            return
        self._log("Удалён шейдерпак: " + shader["name"])
        self._set_status("Шейдерпак удалён", ui.SUCCESS)
        self._refresh_shader_installed()

    def _open_shaders_folder(self) -> None:
        path = self._shaders_dir()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    def _install_shader_loader(self) -> None:
        if not self._is_modded():
            messagebox.showwarning(
                "Шейдеры", "Сначала выберите Fabric, Quilt, Forge или "
                           "NeoForge на главной.")
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        loader = self.loader
        mods_dir = self._mods_dir()
        self._set_status("Устанавливаю Iris/Oculus…")
        self._log("Установка шейдерного загрузчика для %s %s"
                  % (core.LOADER_NAMES.get(loader, loader), version))

        def work():
            try:
                entries = shaders.install_loader(
                    loader, version, mods_dir,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("shader_loader_done", entries))
            except modrinth.ModrinthError as exc:
                self.q.put(("shader_loader_error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("shader_loader_error", "Ошибка: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_shader_loader_done(self, entries: list) -> None:
        names = ", ".join(entry.get("slug") or entry.get("filename") or ""
                          for entry in entries)
        self.installed_loaded = False
        self._log("Шейдерный загрузчик установлен: " + names)
        self._set_status("Iris/Oculus установлен ✔", ui.SUCCESS)
        self._refresh_installed()

    def _on_shader_loader_error(self, text: str) -> None:
        self._log("Шейдерный загрузчик: " + text)
        self._set_status("Не удалось установить Iris/Oculus", ui.DANGER)
        messagebox.showerror("Шейдеры", text)

    # -------------------------------------------------------------- tools --
    def _build_tools(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(2, weight=1)

        header = self._page_header(
            page, "Инструменты",
            "Ресурспаки, оптимизация, бэкапы и проверка файлов")
        chip = tk.Frame(header, bg=ui.CARD, padx=12, pady=8)
        chip.grid(row=0, column=1, sticky="e")
        self.tools_chip = tk.Label(chip, text="", bg=ui.CARD, fg=ui.MUTED,
                                   font=ui.font(9))
        self.tools_chip.pack(anchor="e")

        self.tools_tabs = ui.TabBar(
            page, (("resource_search", "Ресурспаки"),
                   ("resource_installed", "Мои ресурсы"),
                   ("optimization", "Оптимизация"),
                   ("backups", "Бэкапы"),
                   ("integrity", "Целостность")),
            self.tools_tab_var, command=self._on_tools_tab, bg=ui.BG)
        self.tools_tabs.grid(row=1, column=0, sticky="w", padx=26,
                             pady=(0, 10))

        content = tk.Frame(page, bg=ui.BG)
        content.grid(row=2, column=0, sticky="nsew", padx=26, pady=(0, 18))
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)

        builders = (
            ("resource_search", self._build_resource_search_pane),
            ("resource_installed", self._build_resource_installed_pane),
            ("optimization", self._build_optimization_pane),
            ("backups", self._build_backups_pane),
            ("integrity", self._build_integrity_pane),
        )
        self.tools_panes = {}
        for key, builder in builders:
            pane = builder(content)
            pane.grid(row=0, column=0, sticky="nsew")
            self.tools_panes[key] = pane
        self._show_tools_tab(self.tools_tab_var.get())
        self._update_tools_chip()
        return page

    def _build_resource_search_pane(self, parent) -> tk.Frame:
        pane = tk.Frame(parent, bg=ui.BG)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(1, weight=1)

        toolbar = tk.Frame(pane, bg=ui.BG)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        toolbar.columnconfigure(0, weight=1)
        self.resource_entry = ttk.Entry(
            toolbar, textvariable=self.resource_query_var, font=ui.font(10))
        self.resource_entry.grid(row=0, column=0, sticky="ew", ipady=3)
        self.resource_entry.bind("<Return>",
                                 lambda _e: self._search_resources())
        self.resource_placeholder = tk.Label(
            self.resource_entry, text="Например: Fresh Animations, BSL",
            bg=ui.CARD, fg=ui.MUTED, font=ui.font(9), cursor="xterm")
        self.resource_placeholder.place(x=8, rely=0.5, anchor="w")
        self.resource_placeholder.bind(
            "<Button-1>", lambda _e: self.resource_entry.focus_set())
        self.resource_entry.bind(
            "<FocusIn>",
            lambda _e: self._update_resource_placeholder(), add="+")
        self.resource_entry.bind(
            "<FocusOut>",
            lambda _e: self._update_resource_placeholder(), add="+")
        self.resource_query_var.trace_add(
            "write", lambda *_: self._update_resource_placeholder())
        self._update_resource_placeholder()
        ttk.Button(toolbar, text="Найти",
                   command=self._search_resources).grid(
            row=0, column=1, padx=(8, 0))
        self.resource_sort = ttk.Combobox(
            toolbar, textvariable=self.resource_sort_var, state="readonly",
            width=17, font=ui.font(9),
            values=[label for _key, label in modrinth.SORTS])
        self.resource_sort.grid(row=0, column=2, padx=(8, 0), ipady=2)
        self.resource_sort.bind(
            "<<ComboboxSelected>>", lambda _e: self._search_resources())

        holder, inner, canvas = self._make_scroll(pane)
        holder.grid(row=1, column=0, sticky="nsew")
        self.resource_results = inner
        self.resource_results_canvas = canvas
        return pane

    def _build_resource_installed_pane(self, parent) -> tk.Frame:
        pane = tk.Frame(parent, bg=ui.BG)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(1, weight=1)
        top = tk.Frame(pane, bg=ui.BG)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.columnconfigure(0, weight=1)
        self.resource_dir_label = tk.Label(
            top, text="", bg=ui.BG, fg=ui.MUTED, font=ui.font(8), anchor="w")
        self.resource_dir_label.grid(row=0, column=0, sticky="w")
        ttk.Button(top, text="Открыть папку",
                   command=self._open_resource_folder).grid(
            row=0, column=1, padx=(8, 0))
        ttk.Button(top, text="Обновить",
                   command=self._refresh_resource_installed).grid(
            row=0, column=2, padx=(8, 0))
        holder, inner, canvas = self._make_scroll(pane)
        holder.grid(row=1, column=0, sticky="nsew")
        self.resource_installed_results = inner
        self.resource_installed_canvas = canvas
        return pane

    def _build_optimization_pane(self, parent) -> tk.Frame:
        pane = tk.Frame(parent, bg=ui.BG)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(2, weight=1)
        head = tk.Frame(pane, bg=ui.BG)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        self.optimization_info = tk.Label(
            head, text="", bg=ui.BG, fg=ui.FG, font=ui.font(10, "bold"),
            anchor="w")
        self.optimization_info.grid(row=0, column=0, sticky="w")
        self.optimization_btn = ui.RoundedButton(
            head, text="Установить всё", height=34, width=152,
            bg=ui.BG, font_=ui.font(9, "bold"),
            command=self._install_optimization)
        self.optimization_btn.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self.optimization_fps_btn = ui.RoundedButton(
            head, text="FPS+ сборка", height=34, width=136,
            fill=ui.LAUNCH, hover=ui.LAUNCH_HOVER, fg=ui.ON_LAUNCH,
            bg=ui.BG, font_=ui.font(9, "bold"),
            command=self._fps_plus)
        self.optimization_fps_btn.grid(row=0, column=1, sticky="e")
        tk.Label(pane, text="FPS+ создаёт отдельную сборку на Fabric с большим "
                            "набором оптимизационных модов и зависимостями.",
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(8), anchor="w").grid(
            row=1, column=0, sticky="w", pady=(6, 8))
        holder, inner, canvas = self._make_scroll(pane)
        holder.grid(row=2, column=0, sticky="nsew")
        self.optimization_results = inner
        self.optimization_canvas = canvas
        return pane

    def _build_backups_pane(self, parent) -> tk.Frame:
        pane = tk.Frame(parent, bg=ui.BG)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(1, weight=1)
        top = tk.Frame(pane, bg=ui.BG)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.columnconfigure(0, weight=1)
        self.backups_dir_label = tk.Label(
            top, text="", bg=ui.BG, fg=ui.MUTED, font=ui.font(8), anchor="w")
        self.backups_dir_label.grid(row=0, column=0, sticky="w")
        self.backup_create_btn = ttk.Button(
            top, text="Создать бэкап", command=self._create_backup)
        self.backup_create_btn.grid(row=0, column=1, padx=(8, 0))
        ttk.Button(top, text="Открыть папку",
                   command=self._open_backups_folder).grid(
            row=0, column=2, padx=(8, 0))
        ttk.Button(top, text="Обновить",
                   command=self._refresh_backups).grid(
            row=0, column=3, padx=(8, 0))
        holder, inner, canvas = self._make_scroll(pane)
        holder.grid(row=1, column=0, sticky="nsew")
        self.backups_results = inner
        self.backups_canvas = canvas
        return pane

    def _build_integrity_pane(self, parent) -> tk.Frame:
        pane = tk.Frame(parent, bg=ui.BG)
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(2, weight=1)
        head = tk.Frame(pane, bg=ui.BG)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        self.integrity_info = tk.Label(
            head, text="", bg=ui.BG, fg=ui.FG, font=ui.font(10, "bold"),
            anchor="w")
        self.integrity_info.grid(row=0, column=0, sticky="w")
        self.integrity_check_btn = ttk.Button(
            head, text="Проверить", command=lambda: self._run_integrity(False))
        self.integrity_check_btn.grid(row=0, column=1, padx=(8, 0))
        self.integrity_repair_btn = ttk.Button(
            head, text="Починить", command=lambda: self._run_integrity(True))
        self.integrity_repair_btn.grid(row=0, column=2, padx=(8, 0))
        tk.Label(pane, text="Сверяются клиент, библиотеки, индекс и файлы "
                            "ресурсов; «Починить» докачивает отсутствующее.",
                 bg=ui.BG, fg=ui.MUTED, font=ui.font(8), anchor="w").grid(
            row=1, column=0, sticky="w", pady=(6, 8))
        card = ui.Card(pane, height=260, padding=12, bg=ui.BG)
        card.grid(row=2, column=0, sticky="nsew")
        body = card.body
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.integrity_text = tk.Text(
            body, wrap="word", bg=ui.CARD, fg=ui.LOG_FG,
            insertbackground=ui.FG, relief="flat", bd=0,
            highlightthickness=0, font=("Consolas", 9), padx=4, pady=4)
        self.integrity_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, command=self.integrity_text.yview,
                               style="Vertical.TScrollbar")
        scroll.grid(row=0, column=1, sticky="ns", padx=(6, 0))
        self.integrity_text.configure(yscrollcommand=scroll.set,
                                      state="disabled")
        return pane

    def _tools_dir(self) -> Path:
        return self._instance_dir()

    def _resource_icons_dir(self) -> Path:
        return self._game_root() / "launcher" / "resource_icons"

    def _update_resource_placeholder(self) -> None:
        placeholder = getattr(self, "resource_placeholder", None)
        if placeholder is None:
            return
        try:
            focused = self.focus_get() is self.resource_entry
        except (tk.TclError, KeyError):
            focused = False
        if self.resource_query_var.get() or focused:
            placeholder.place_forget()
        else:
            placeholder.place(x=8, rely=0.5, anchor="w")

    def _update_tools_chip(self) -> None:
        label = getattr(self, "tools_chip", None)
        if label is None:
            return
        instance = self._active_instance().get("name") or "Сборка"
        version = self.ver_var.get() or "версия не выбрана"
        try:
            label.configure(text="%s • %s • %s"
                                 % (instance, version, self._loader_label()))
        except tk.TclError:
            pass

    def _on_tools_tab(self) -> None:
        self._show_tools_tab(self.tools_tab_var.get())

    def _show_tools_tab(self, name: str) -> None:
        for key, pane in getattr(self, "tools_panes", {}).items():
            if key == name:
                pane.grid()
            else:
                pane.grid_remove()
        if name == "resource_installed":
            self._refresh_resource_installed()
        elif name == "optimization":
            self._refresh_optimization()
        elif name == "backups":
            self._refresh_backups()
        elif name == "integrity":
            self._refresh_integrity_info()

    def _on_tools_open(self) -> None:
        self._update_tools_chip()
        name = self.tools_tab_var.get()
        if name == "resource_installed":
            self._refresh_resource_installed()
        elif name == "optimization":
            self._refresh_optimization()
        elif name == "backups":
            self._refresh_backups()
        elif name == "integrity":
            self._refresh_integrity_info()
        elif name == "resource_search":
            version = self.ver_var.get().strip()
            if version and (not self.resource_hits
                            or version != self._resource_search_key):
                self._search_resources()

    def _reset_tools_cache(self) -> None:
        self.resource_hits = []
        self.resource_offset = 0
        self.resource_total = 0
        self._resource_search_key = None
        self.resource_installed = []
        self._resource_installing = False
        self.backups_list = []
        self._integrity_report = None
        self._destroy_resource_more()
        for attr in ("resource_results", "resource_installed_results",
                     "backups_results"):
            widget = getattr(self, attr, None)
            if widget is None:
                continue
            try:
                for child in widget.winfo_children():
                    child.destroy()
            except tk.TclError:
                pass
        self._set_integrity_text("")

    # -- ресурспаки ---------------------------------------------------------
    def _resource_sort_key(self) -> str:
        label = self.resource_sort_var.get()
        for key, text in modrinth.SORTS:
            if text == label:
                return key
        return "relevance"

    def _search_resources(self, append: bool = False) -> None:
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия",
                                   "Сначала выберите версию Minecraft")
            return
        query = self.resource_query_var.get().strip()
        offset = self.resource_offset if append else 0
        sort = self._resource_sort_key()
        self.resource_search_seq += 1
        seq = self.resource_search_seq
        if not append:
            self.resource_offset = 0
        self._resource_search_key = version
        self._set_status("Ищу ресурспаки на Modrinth…")

        def work():
            try:
                hits, total = modrinth.search(
                    query, version, "", offset, 20, sort,
                    project_type="resourcepack")
                icons = modrinth.fetch_icons(hits, self._resource_icons_dir())
                self.q.put(("resource_search",
                            (seq, hits, total, icons, append)))
            except modrinth.ModrinthError as exc:
                self.q.put(("resource_search_error", (seq, str(exc))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("resource_search_error",
                            (seq, "Ошибка поиска: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_resource_search(self, seq, hits, total, icons,
                            append) -> None:
        if seq != self.resource_search_seq:
            return
        self.resource_total = total
        self._mod_icons.update(icons)
        if not append:
            self.resource_hits = []
            self._destroy_resource_more()
        self.resource_hits.extend(hits)
        self._draw_resource_rows(hits, icons, append)
        self.resource_offset = len(self.resource_hits)
        self._update_resource_more()
        self._set_status("Найдено ресурспаков: %d" % total)

    def _draw_resource_rows(self, hits, icons, append) -> None:
        if not append:
            for child in self.resource_results.winfo_children():
                child.destroy()
            try:
                self.resource_results_canvas.yview_moveto(0)
            except tk.TclError:
                pass
        for hit in hits:
            self._draw_resource_row(hit, icons.get(hit.get("project_id")))

    def _draw_resource_row(self, hit, icon_path) -> None:
        row = ui.Card(self.resource_results, height=100, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)
        slug = hit.get("slug") or hit.get("project_id") or ""
        title_text = hit.get("title") or slug
        icon = None
        if icon_path:
            try:
                image = tk.PhotoImage(file=str(icon_path))
                self._mod_icon_images[slug] = image
                icon = tk.Label(body, image=image, bg=ui.CARD)
            except tk.TclError:
                icon = None
        if icon is None:
            icon = ui.Avatar(body, letter=title_text[:1], size=42,
                             bg=ui.CARD)
        icon.grid(row=0, column=0, rowspan=3, padx=(0, 12))
        tk.Label(body, text=title_text, bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold"), anchor="w").grid(
            row=0, column=1, sticky="w")
        description = tk.Label(
            body, text=hit.get("description") or "", bg=ui.CARD,
            fg=ui.MUTED, font=ui.font(8), anchor="w", justify="left",
            wraplength=420)
        description.grid(row=1, column=1, sticky="w", pady=(2, 0))

        def on_resize(event):
            description.configure(wraplength=max(200, event.width - 280))

            def fit():
                try:
                    row.fit_height()
                except tk.TclError:
                    pass

            row.after_idle(fit)

        row.bind("<Configure>", on_resize, add="+")
        bits = []
        downloads = int(hit.get("downloads") or 0)
        if downloads:
            bits.append("%s загрузок" % self._format_count(downloads))
        if hit.get("author"):
            bits.append(str(hit["author"]))
        if bits:
            tk.Label(body, text=" • ".join(bits), bg=ui.CARD, fg=ui.SUBTLE,
                     font=ui.font(8), anchor="w").grid(
                row=2, column=1, sticky="w", pady=(2, 0))
        button = ui.RoundedButton(
            body, text="Установить", height=34, width=122, bg=ui.CARD,
            command=lambda h=hit: self._install_resource(h))
        button.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        self._bind_wheel_tree(row, self.resource_results_canvas)

    def _destroy_resource_more(self) -> None:
        more = self._resource_more
        self._resource_more = None
        if more is not None:
            try:
                more.destroy()
            except tk.TclError:
                pass

    def _update_resource_more(self) -> None:
        self._destroy_resource_more()
        if self.resource_offset >= self.resource_total or not self.resource_hits:
            return
        self._resource_more = ttk.Button(
            self.resource_results, text="Показать ещё",
            command=lambda: self._search_resources(True))
        self._resource_more.pack(pady=(2, 12))
        self._bind_wheel_tree(self._resource_more,
                              self.resource_results_canvas)

    def _install_resource(self, hit) -> None:
        if self._resource_installing:
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        self._resource_installing = True
        slug = hit.get("slug") or hit.get("project_id") or ""
        instance_dir = self._instance_dir()
        self._set_status("Устанавливаю «%s»…" % (hit.get("title") or slug))

        def work():
            try:
                path = resourcepacks.install(
                    hit["project_id"], version, instance_dir, root=hit,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("resource_done", (path, path.name)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("resource_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_resource_done(self, path, name: str) -> None:
        self._resource_installing = False
        self._log("Установлен ресурспак: %s" % name)
        self._set_status("Ресурспак «%s» установлен" % name, ui.SUCCESS)
        self._refresh_resource_installed()

    def _on_resource_error(self, text: str) -> None:
        self._resource_installing = False
        self._set_status("Ошибка установки ресурспака", ui.DANGER)
        self._log("Ресурспаки: %s" % text)
        messagebox.showerror("Ресурспаки", text)

    def _refresh_resource_installed(self) -> None:
        self.resource_installed = resourcepacks.installed(
            self._instance_dir())
        self._render_resource_installed()

    def _render_resource_installed(self) -> None:
        inner = getattr(self, "resource_installed_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        try:
            self.resource_dir_label.configure(
                text="Папка: " + self._short_text(
                    str(resourcepacks.folder(self._instance_dir())), 70))
        except tk.TclError:
            pass
        if not self.resource_installed:
            tk.Label(inner, text="Ресурспаков пока нет — найдите их во "
                                 "вкладке «Ресурспаки».",
                     bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).pack(
                anchor="w", padx=4, pady=10)
            return
        for pack in self.resource_installed:
            self._draw_resource_installed_row(inner, pack)

    def _draw_resource_installed_row(self, parent, pack: dict) -> None:
        row = ui.Card(parent, height=88, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)
        ui.Avatar(body, letter=pack["name"][:1] or "▧", size=40,
                  bg=ui.CARD).grid(row=0, column=0, rowspan=3,
                                   padx=(0, 12))
        tk.Label(body, text=self._short_text(pack["name"], 54),
                 bg=ui.CARD, fg=ui.FG, font=ui.font(10, "bold"),
                 anchor="w").grid(row=0, column=1, sticky="w")
        meta = ["%.1f МБ" % (pack["size"] / 1048576.0),
                "включён" if pack["enabled"] else "отключён"]
        tk.Label(body, text=" • ".join(meta), bg=ui.CARD,
                 fg=ui.SUCCESS if pack["enabled"] else ui.MUTED,
                 font=ui.font(8), anchor="w").grid(
            row=1, column=1, sticky="w", pady=(2, 0))
        tk.Label(body, text=self._short_text(pack["filename"], 64),
                 bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))
        actions = tk.Frame(body, bg=ui.CARD)
        actions.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        toggle = ui.RoundedButton(
            actions, text="Отключить" if pack["enabled"] else "Включить",
            height=28, width=108, bg=ui.CARD, fill=ui.CARD_SOFT,
            hover=ui.CARD_HOVER, fg=ui.FG, font_=ui.font(8, "bold"),
            command=lambda p=pack: self._toggle_resource(p))
        toggle.pack(anchor="e", pady=(0, 3))
        delete = tk.Label(actions, text="Удалить", bg=ui.CARD,
                          fg=ui.DANGER, font=ui.font(8), cursor="hand2")
        delete.pack(anchor="e")
        delete.bind("<Button-1>",
                    lambda _e, p=pack: self._delete_resource(p))
        self._bind_wheel_tree(row, self.resource_installed_canvas)

    def _toggle_resource(self, pack: dict) -> None:
        enabled = not pack["enabled"]
        try:
            resourcepacks.set_enabled(self._instance_dir(), pack["path"],
                                      enabled)
        except OSError as exc:
            messagebox.showerror("Ресурспаки", str(exc))
            return
        self._log(("Включён ресурспак: " if enabled else
                   "Отключён ресурспак: ") + pack["name"])
        self._set_status("Ресурспак %s"
                         % ("включён" if enabled else "отключён"),
                         ui.SUCCESS)
        self._refresh_resource_installed()

    def _delete_resource(self, pack: dict) -> None:
        if not messagebox.askyesno(
                "Удалить ресурспак",
                "Удалить «%s» из папки resourcepacks?" % pack["name"]):
            return
        try:
            resourcepacks.remove(self._instance_dir(), pack["path"])
        except (OSError, ValueError) as exc:
            messagebox.showerror("Ресурспаки",
                                 "Не удалось удалить файл:\n%s" % exc)
            return
        self._log("Удалён ресурспак: " + pack["name"])
        self._set_status("Ресурспак удалён", ui.SUCCESS)
        self._refresh_resource_installed()

    def _open_resource_folder(self) -> None:
        path = resourcepacks.folder(self._instance_dir())
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    # -- оптимизация --------------------------------------------------------
    def _refresh_optimization(self) -> None:
        loader = self.loader
        version = self.ver_var.get().strip() or "версия не выбрана"
        try:
            self.optimization_info.configure(
                text="%s • %s • %s"
                     % (self._active_instance().get("name") or "Сборка",
                        version, core.LOADER_NAMES.get(loader, loader)))
        except tk.TclError:
            pass
        installed = optimization.installed_ids(self._mods_dir())
        self._render_optimization(installed)
        try:
            if loader in MODDED_LOADERS:
                self.optimization_btn.configure(state="normal")
            else:
                self.optimization_btn.configure(state="disabled")
        except tk.TclError:
            pass
        fps_btn = getattr(self, "optimization_fps_btn", None)
        if fps_btn is not None:
            try:
                ready = bool(self.ver_var.get().strip()) and not self._fps_busy
                fps_btn.configure(state="normal" if ready else "disabled")
            except tk.TclError:
                pass

    def _render_optimization(self, installed: set) -> None:
        inner = getattr(self, "optimization_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        presets = optimization.presets(self.loader)
        if not presets:
            tk.Label(inner, text="Для Vanilla базовый набор недоступен — "
                                 "выберите Fabric, Quilt, Forge или NeoForge. "
                                 "Кнопка FPS+ сама создаст сборку на Fabric.",
                     bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).pack(
                anchor="w", padx=4, pady=10)
            return
        for slug, title, mod_id in presets:
            row = ui.Card(inner, height=58, padding=10, bg=ui.BG)
            row.pack(fill="x", pady=(0, 8), padx=2)
            body = row.body
            body.columnconfigure(1, weight=1)
            ui.Avatar(body, letter=title[:1], size=34,
                      bg=ui.CARD).grid(row=0, column=0, rowspan=2,
                                       padx=(0, 10))
            tk.Label(body, text=title, bg=ui.CARD, fg=ui.FG,
                     font=ui.font(9, "bold"), anchor="w").grid(
                row=0, column=1, sticky="w")
            tk.Label(body, text="Modrinth • " + slug, bg=ui.CARD,
                     fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
                row=1, column=1, sticky="w")
            ok = (mod_id or "").lower() in installed
            tk.Label(body, text="установлен" if ok else "не установлен",
                     bg=ui.CARD, fg=ui.SUCCESS if ok else ui.MUTED,
                     font=ui.font(8), anchor="e").grid(
                row=0, column=2, rowspan=2, sticky="e", padx=(10, 0))
            self._bind_wheel_tree(row, self.optimization_canvas)

    def _install_optimization(self) -> None:
        if self._optimization_busy:
            return
        if self.loader not in MODDED_LOADERS:
            messagebox.showwarning(
                "Оптимизация", "Сначала выберите Fabric, Quilt, Forge "
                               "или NeoForge.")
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        loader = self.loader
        mods_dir = self._mods_dir()
        self._optimization_busy = True
        try:
            self.optimization_btn.configure(state="disabled")
        except tk.TclError:
            pass
        self._set_status("Устанавливаю оптимизационные моды…")
        self._log("Оптимизация для %s %s"
                  % (core.LOADER_NAMES.get(loader, loader), version))

        def work():
            try:
                result = optimization.install(
                    loader, version, mods_dir,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("optimization_done", result))
            except modrinth.ModrinthError as exc:
                self.q.put(("optimization_error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("optimization_error", "Ошибка: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_optimization_done(self, result: dict) -> None:
        self._optimization_busy = False
        installed = result.get("installed") or []
        missing = result.get("missing") or []
        self.installed_loaded = False
        self._log("Оптимизация: установлено %d файлов" % len(installed))
        if missing:
            names = ", ".join(item.get("title") or item.get("slug") or ""
                              for item in missing[:6])
            self._log("Пропущены: " + names)
            self._set_status("Оптимизация установлена не полностью",
                             ui.DANGER)
            messagebox.showwarning(
                "Оптимизация",
                "Не удалось найти версии для: %s" % names)
        else:
            self._set_status("Оптимизационные моды установлены ✔",
                             ui.SUCCESS)
        self._refresh_optimization()
        self._refresh_installed()

    def _on_optimization_error(self, text: str) -> None:
        self._optimization_busy = False
        self._set_status("Не удалось установить оптимизацию", ui.DANGER)
        self._log("Оптимизация: " + text)
        messagebox.showerror("Оптимизация", text)
        self._refresh_optimization()

    # -- FPS+: отдельная оптимизированная сборка --------------------------
    def _fps_plus(self) -> None:
        """Создаёт новую сборку с большим набором оптимизационных модов."""
        if self._fps_busy or self.busy:
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning(
                "FPS+", "Сначала выберите версию Minecraft на главном экране.")
            return
        loader = "fabric"
        items = optimization.fps_presets(loader)
        if not items:
            messagebox.showwarning(
                "FPS+", "Для этого загрузчика нет набора оптимизации.")
            return
        self._fps_busy = True
        self._fps_set_busy(True)
        if loader != self.loader:
            self._log("FPS+: сборка создаётся на Fabric — там доступны "
                      "Sodium и остальные оптимизационные моды")
        self._set_status("FPS+: подбираю моды для Minecraft %s…" % version)
        self._log("FPS+: набор %s для %s, модов: %d"
                  % (core.LOADER_NAMES.get(loader, loader), version,
                     len(items)))

        def work():
            try:
                built = optimization.build_plan(
                    loader, version, items=items,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("fps_plan", (loader, version, built)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("fps_error", "Не удалось подобрать моды: %s"
                            % exc))

        threading.Thread(target=work, daemon=True).start()

    def _fps_set_busy(self, active: bool) -> None:
        button = getattr(self, "optimization_fps_btn", None)
        if button is not None:
            try:
                button.configure(state="disabled" if active else "normal")
            except tk.TclError:
                pass
        card = getattr(self, "home_fps_card", None)
        if card is not None and active:
            card.set_subtitle("Собираю сборку — это займёт минуту…")
        if not active:
            self._refresh_home_cards()

    def _system_ram_mb(self) -> int:
        try:
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(
                    ctypes.byref(status)):
                return 0
            return int(status.ullTotalPhys // (1024 * 1024))
        except Exception:  # noqa: BLE001 - не критично
            return 0

    def _apply_fps_defaults(self, instance: dict) -> None:
        """Готовит новую сборку FPS+: память и настройки графики."""
        folder = instances.instance_dir(self._game_root(), instance)
        wrote = optimization.write_fps_options(folder)
        target = 4096
        total = self._system_ram_mb()
        if total and total < 7500:
            target = 3072 if total >= 5500 else 2048
        current = self._memory()
        memory = max(current, target)
        instance["memory_mb"] = memory
        self._log("FPS+: память %d МБ, render 8, simulation 6%s"
                  % (memory, ", настройки записаны" if wrote else ""))

    def _on_fps_plan(self, loader: str, version: str, built: dict) -> None:
        entries = built.get("plans") or []
        missing = built.get("missing") or []
        if not entries:
            self._on_fps_error(
                "Не нашлось ни одного мода для Minecraft %s на %s.\n"
                "Выберите другую версию игры или загрузчик."
                % (version, core.LOADER_NAMES.get(loader, loader)))
            return
        name = self._ai_unique_name("FPS+")
        try:
            instance = instances.create(
                self.cfg, self._game_root(), name, version, loader)
        except (ValueError, OSError) as exc:
            self._on_fps_error("Не удалось создать сборку:\n%s" % exc)
            return
        self.ver_var.set(version)
        self._apply_instance_state(instance)
        self._apply_fps_defaults(instance)
        self._save_config()
        mods_dir = instances.instance_dir(
            self._game_root(), instance) / "mods"
        self._set_status("FPS+: устанавливаю %d модов в «%s»…"
                         % (len(entries), name))
        self._log("FPS+: создана сборка «%s» (%s, %s)"
                  % (name, version, core.LOADER_NAMES.get(loader, loader)))

        def work():
            try:
                installed = modrinth.install_plan(
                    entries, mods_dir,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("fps_done", (instance, len(installed),
                                         len(entries), missing)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("fps_error", "Ошибка установки модов: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_fps_done(self, instance: dict, installed: int, total: int,
                     missing: list) -> None:
        self._fps_busy = False
        self._fps_set_busy(False)
        name = instance.get("name") or "FPS+"
        self._log("FPS+: «%s» — установлено файлов %d из %d"
                  % (name, installed, total))
        self._reset_mods_cache()
        self._reload_versions()
        self._render_instances()
        self._update_chip()
        self._update_info()
        self._show("instances")
        self._set_status("Сборка «%s» готова ✔" % name, ui.SUCCESS)
        text = ("Сборка «%s» создана.\n\n"
                "Minecraft %s · %s\nУстановлено файлов: %d\n\n"
                "Все оптимизационные моды уже лежат в её папке mods. "
                "Запускать игру можно с главного экрана."
                % (name, instance.get("version") or "",
                   core.LOADER_NAMES.get(
                       instances.loader_of(instance),
                       instances.loader_of(instance)),
                   installed))
        if missing:
            names = ", ".join(item.get("title") or item.get("slug") or ""
                              for item in missing[:8])
            text += ("\n\nДля этой версии не нашлись: %s. "
                     "Они пропущены — сборка всё равно работает." % names)
        messagebox.showinfo("FPS+ готово", text)

    def _on_fps_error(self, text: str) -> None:
        self._fps_busy = False
        self._fps_set_busy(False)
        self._set_status("FPS+: не удалось собрать сборку", ui.DANGER)
        self._log("FPS+: " + text)
        messagebox.showerror("FPS+", text)

    # -- бэкапы миров -------------------------------------------------------
    def _refresh_backups(self) -> None:
        instance_dir = self._instance_dir()
        self.backups_list = backups.entries(instance_dir)
        self._render_backups()
        try:
            self.backups_dir_label.configure(
                text="Папка: " + self._short_text(
                    str(backups.folder(instance_dir)), 66))
        except tk.TclError:
            pass

    def _render_backups(self) -> None:
        inner = getattr(self, "backups_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        if not self.backups_list:
            tk.Label(inner, text="Бэкапов пока нет. Создайте копию миров "
                                 "перед запуском игры.",
                     bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).pack(
                anchor="w", padx=4, pady=10)
            return
        for entry in self.backups_list:
            self._draw_backup_row(inner, entry)

    def _draw_backup_row(self, parent, entry: dict) -> None:
        row = ui.Card(parent, height=82, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)
        ui.Avatar(body, letter="⛁", size=38, bg=ui.CARD).grid(
            row=0, column=0, rowspan=3, padx=(0, 12))
        tk.Label(body, text=self._short_text(entry["name"], 58),
                 bg=ui.CARD, fg=ui.FG, font=ui.font(10, "bold"),
                 anchor="w").grid(row=0, column=1, sticky="w")
        stamp = time.strftime("%d.%m.%Y %H:%M",
                              time.localtime(entry["mtime"]))
        tk.Label(body, text="%s • %.1f МБ"
                            % (stamp, entry["size"] / 1048576.0),
                 bg=ui.CARD, fg=ui.MUTED, font=ui.font(8), anchor="w").grid(
            row=1, column=1, sticky="w", pady=(2, 0))
        tk.Label(body, text="Папка saves активной сборки", bg=ui.CARD,
                 fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))
        actions = tk.Frame(body, bg=ui.CARD)
        actions.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        restore = ui.RoundedButton(
            actions, text="Восстановить", height=28, width=112,
            bg=ui.CARD, fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(8, "bold"),
            command=lambda e=entry: self._restore_backup(e))
        restore.pack(anchor="e", pady=(0, 3))
        delete = tk.Label(actions, text="Удалить", bg=ui.CARD,
                          fg=ui.DANGER, font=ui.font(8), cursor="hand2")
        delete.pack(anchor="e")
        delete.bind("<Button-1>", lambda _e, e=entry:
                    self._delete_backup(e))
        self._bind_wheel_tree(row, self.backups_canvas)

    def _set_backup_busy(self, busy: bool) -> None:
        self._backup_busy = busy
        try:
            self.backup_create_btn.configure(
                state="disabled" if busy else "normal")
        except tk.TclError:
            pass

    def _create_backup(self) -> None:
        if self._backup_busy:
            return
        instance_dir = self._instance_dir()
        self._set_backup_busy(True)
        self._set_status("Создаю бэкап миров…")

        def work():
            try:
                archive = backups.create(
                    instance_dir,
                    log=lambda line: self.q.put(("log", line)),
                    progress=lambda done, total, text: self.q.put(
                        ("backup_progress", (done, total, text))))
                self.q.put(("backup_done", archive.name))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("backup_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _restore_backup(self, entry: dict) -> None:
        if self._backup_busy:
            return
        if not messagebox.askyesno(
                "Восстановить миры",
                "Текущие миры будут заменены содержимым «%s».\n"
                "Перед восстановлением автоматически создаётся бэкап.\n"
                "Продолжить?" % entry["name"]):
            return
        instance_dir = self._instance_dir()
        self._set_backup_busy(True)
        self._set_status("Восстанавливаю миры…")

        def work():
            try:
                backups.restore(
                    instance_dir, entry["path"], make_backup=True,
                    log=lambda line: self.q.put(("log", line)),
                    progress=lambda done, total, text: self.q.put(
                        ("backup_progress", (done, total, text))))
                self.q.put(("backup_restored", entry["name"]))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("backup_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _delete_backup(self, entry: dict) -> None:
        if self._backup_busy:
            return
        if not messagebox.askyesno("Удалить бэкап",
                                   "Удалить «%s»?" % entry["name"]):
            return
        try:
            backups.remove(self._instance_dir(), entry["path"])
        except backups.BackupError as exc:
            messagebox.showerror("Бэкапы", str(exc))
            return
        self._log("Удалён бэкап: " + entry["name"])
        self._set_status("Бэкап удалён", ui.SUCCESS)
        self._refresh_backups()

    def _open_backups_folder(self) -> None:
        path = backups.folder(self._instance_dir())
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    def _on_backup_done(self, name: str) -> None:
        self._set_backup_busy(False)
        self._set_status("Бэкап «%s» создан" % name, ui.SUCCESS)
        self._log("Создан бэкап: " + name)
        self._refresh_backups()

    def _on_backup_restored(self, name: str) -> None:
        self._set_backup_busy(False)
        self._set_status("Миры восстановлены из «%s»" % name, ui.SUCCESS)
        self._log("Восстановлены миры из " + name)
        self._refresh_backups()
        self._refresh_home_cards()

    def _on_backup_error(self, text: str) -> None:
        self._set_backup_busy(False)
        self._set_status("Ошибка резервного копирования", ui.DANGER)
        self._log("Бэкапы: " + text)
        messagebox.showerror("Бэкапы", text)

    # -- целостность --------------------------------------------------------
    def _refresh_integrity_info(self) -> None:
        version = self.ver_var.get().strip() or "версия не выбрана"
        try:
            self.integrity_info.configure(
                text="%s • %s • %s"
                     % (self._active_instance().get("name") or "Сборка",
                        version, self._loader_label()))
        except tk.TclError:
            pass

    def _set_integrity_busy(self, busy: bool) -> None:
        self._integrity_busy = busy
        try:
            self.integrity_check_btn.configure(
                state="disabled" if busy else "normal")
            self.integrity_repair_btn.configure(
                state="disabled" if busy else "normal")
        except tk.TclError:
            pass

    def _set_integrity_text(self, text: str) -> None:
        widget = getattr(self, "integrity_text", None)
        if widget is None:
            return
        try:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            if text:
                widget.insert("1.0", text)
            widget.configure(state="disabled")
        except tk.TclError:
            pass

    def _format_integrity_report(self, repair: bool, report: dict,
                                 warning: str = "") -> str:
        lines = []
        if warning:
            lines.append(warning)
            lines.append("")
        if repair:
            before = report.get("before") or {}
            after = report.get("after") or {}
            lines.append("Починка завершена.")
            lines.append("Скачано файлов: %d" % int(
                report.get("downloaded") or 0))
            lines.append("Было отсутствующих: %d (%.1f МБ)"
                         % (int(before.get("missing_count") or 0),
                            int(before.get("missing_bytes") or 0)
                            / 1048576.0))
            lines.append("Осталось отсутствующих: %d (%.1f МБ)"
                         % (int(after.get("missing_count") or 0),
                            int(after.get("missing_bytes") or 0)
                            / 1048576.0))
        else:
            lines.append("Версия: %s" % (report.get("version_id") or "—"))
            lines.append("Проверено файлов: %d"
                         % int(report.get("checked") or 0))
            lines.append("Отсутствует или повреждено: %d (%.1f МБ)"
                         % (int(report.get("missing_count") or 0),
                            int(report.get("missing_bytes") or 0)
                            / 1048576.0))
        by_kind = (report.get("after") if repair else report).get(
            "by_kind") or {}
        if by_kind:
            lines.append("")
            lines.append("По категориям:")
            for kind, info in sorted(by_kind.items()):
                lines.append("  • %s: %d (%.1f МБ)"
                             % (integrity.KIND_NAMES.get(kind, kind),
                                int(info.get("count") or 0),
                                int(info.get("bytes") or 0) / 1048576.0))
        failures = report.get("failed") if repair else None
        if failures:
            lines.append("")
            lines.append("Не удалось скачать:")
            for item in failures[:12]:
                lines.append("  • %s — %s"
                             % (Path(item["path"]).name, item["error"]))
        missing = ((report.get("after") if repair else report).get(
            "missing") or [])
        if missing:
            lines.append("")
            lines.append("Первые отсутствующие файлы:")
            for item in missing[:12]:
                lines.append("  • " + str(item.get("path")))
            if len(missing) > 12:
                lines.append("  … и ещё %d" % (len(missing) - 12))
        if not lines:
            lines.append("Проверка завершена.")
        return "\n".join(lines)

    def _run_integrity(self, repair: bool) -> None:
        if self._integrity_busy:
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        loader = self.loader
        loader_version = self.loader_version
        java = self._selected_java()
        root = self._game_root()
        instance_dir = self._instance_dir()
        self._set_integrity_busy(True)
        self._integrity_report = None
        self._set_integrity_text("Проверяю файлы…")
        self._set_status("Проверяю целостность файлов…")

        def work():
            try:
                launcher = core.MinecraftLauncher(
                    root, game_dir=instance_dir,
                    status=lambda text: self.q.put(("status", text)),
                    log=lambda line: self.q.put(("log", line)),
                    progress=lambda done, total, text: self.q.put(
                        ("integrity_progress", (done, total, text))))
                warning = ""
                if repair:
                    if loader in MODDED_LOADERS:
                        version_id = launcher.install_loader(
                            loader, version, loader_version, java)
                    else:
                        version_id = version
                    report = integrity.repair(
                        launcher, version_id,
                        progress=lambda done, total, text: self.q.put(
                            ("integrity_progress", (done, total, text))),
                        log=lambda line: self.q.put(("log", line)))
                else:
                    version_id = version
                    if loader in MODDED_LOADERS:
                        profile = integrity.find_loader_profile(
                            root, loader, version, loader_version)
                        if profile:
                            version_id = profile
                        else:
                            warning = ("Профиль %s не найден — проверяю "
                                       "базовую версию %s."
                                       % (core.LOADER_NAMES.get(
                                           loader, loader), version))
                    report = integrity.scan(launcher, version_id)
                self.q.put(("integrity_done", (repair, report, warning)))
            except integrity.IntegrityError as exc:
                self.q.put(("integrity_error", str(exc)))
            except core.LauncherError as exc:
                self.q.put(("integrity_error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("integrity_error", "Ошибка: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_integrity_done(self, repair: bool, report: dict,
                           warning: str) -> None:
        self._set_integrity_busy(False)
        self._integrity_report = report
        self._set_integrity_text(
            self._format_integrity_report(repair, report, warning))
        missing = (report.get("after") if repair else report).get(
            "missing_count") or 0
        if missing:
            self._set_status("Найдены отсутствующие файлы: %d" % missing,
                             ui.DANGER)
        else:
            self._set_status("Файлы в порядке ✔", ui.SUCCESS)
        try:
            self.progress.set(0)
            self.percent_var.set("")
        except tk.TclError:
            pass

    def _on_integrity_error(self, text: str) -> None:
        self._set_integrity_busy(False)
        self._set_integrity_text("Не удалось проверить файлы:\n" + text)
        self._set_status("Ошибка проверки файлов", ui.DANGER)
        self._log("Целостность: " + text)
        try:
            self.progress.set(0)
            self.percent_var.set("")
        except tk.TclError:
            pass

    # -- импорт .mrpack -----------------------------------------------------
    def _import_mrpack(self) -> None:
        if self.busy or self._mrpack_busy:
            messagebox.showinfo("Импорт .mrpack",
                                "Дождитесь завершения текущей операции.")
            return
        filename = filedialog.askopenfilename(
            title="Импорт модпака Modrinth",
            filetypes=[("Modrinth modpack", "*.mrpack"),
                       ("Все файлы", "*.*")])
        if not filename:
            return
        try:
            manifest = mrpack.read_manifest(filename)
        except mrpack.MrpackError as exc:
            messagebox.showerror("Импорт .mrpack", str(exc))
            return
        name = self._ask_text("Импорт .mrpack",
                              "Название новой сборки:",
                              manifest["name"])
        if name is None:
            return
        try:
            instance = instances.create(
                self.cfg, self._game_root(), name, manifest["version"],
                manifest["loader"], manifest["loader_version"])
        except (ValueError, OSError) as exc:
            messagebox.showerror("Импорт .mrpack", str(exc))
            return
        self.ver_var.set(str(instance.get("version") or ""))
        self._apply_instance_state(instance)
        self._save_config()
        self._reset_mods_cache()
        self._reset_shaders_cache()
        self._reset_tools_cache()
        self._reload_versions()
        self._update_chip()
        self._update_info()
        self._probe_version()
        self._render_instances()
        self._show("instances")
        target = instances.instance_dir(self._game_root(), instance)
        self._mrpack_busy = True
        self.progress.set(0)
        self._set_status("Импортирую «%s»…" % instance["name"])
        self._log("Импорт .mrpack: %s → %s" % (filename, target))

        def work():
            try:
                result = mrpack.import_into(
                    filename, target,
                    progress=lambda done, total, text: self.q.put(
                        ("mrpack_progress", (done, total, text))),
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("mrpack_done", (instance, result)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mrpack_error", (instance, str(exc))))

        threading.Thread(target=work, daemon=True).start()

    def _on_mrpack_progress(self, done: int, total: int,
                            text: str) -> None:
        try:
            if total:
                self.progress.set(done / float(total))
                self.percent_var.set("%d%%" % int(done * 100 / total))
            self._set_status("Импорт: " + self._short_text(text, 54))
        except tk.TclError:
            pass

    def _on_mrpack_done(self, instance: dict, result: dict) -> None:
        self._mrpack_busy = False
        try:
            self.progress.set(0)
            self.percent_var.set("")
        except tk.TclError:
            pass
        failed = result.get("failed") or []
        self._log("Импорт завершён: %d файлов, %d пропущено, %d ошибок"
                  % (int(result.get("installed") or 0),
                     int(result.get("skipped") or 0), len(failed)))
        self.installed_loaded = False
        if failed:
            self._set_status("Модпак импортирован с ошибками", ui.DANGER)
            text = "\n".join("%s — %s" % (item.get("path"), item.get("error"))
                             for item in failed[:8])
            messagebox.showwarning(
                "Импорт .mrpack",
                "Сборка «%s» создана, но не все файлы скачались:\n\n%s"
                % (instance.get("name"), text))
        else:
            self._set_status("Модпак «%s» импортирован ✔"
                             % instance.get("name"), ui.SUCCESS)
        self._refresh_installed()

    def _on_mrpack_error(self, instance: dict, text: str) -> None:
        self._mrpack_busy = False
        try:
            self.progress.set(0)
            self.percent_var.set("")
        except tk.TclError:
            pass
        self._set_status("Ошибка импорта модпака", ui.DANGER)
        self._log("Импорт .mrpack: " + text)
        messagebox.showerror(
            "Импорт .mrpack",
            "Сборка «%s» создана, но импорт прерван:\n%s"
            % (instance.get("name"), text))

    # ---------------------------------------------------- обновление лаунчера --
    def _set_update_buttons(self, busy: bool = False) -> None:
        try:
            self.update_check_btn.configure(
                state="disabled" if busy else "normal")
            info = self._launcher_update or {}
            if info.get("available"):
                self.update_install_btn.grid()
                self.update_install_btn.configure(
                    state="disabled" if busy else "normal")
            else:
                self.update_install_btn.grid_remove()
        except (AttributeError, tk.TclError):
            pass

    def _check_launcher_update(self, silent: bool = False) -> None:
        if self._launcher_update_busy:
            return
        source = updater.find_manifest(self.cfg, APP_DIR)
        if not source:
            if not silent:
                messagebox.showinfo(
                    "Обновления",
                    "Адрес обновлений не настроен.\n\nУкажите update_url в "
                    "config.json (ссылка на release.json) или положите "
                    "release.json рядом с лаунчером.")
            return
        self._launcher_update_busy = True
        self._launcher_update_silent = silent
        self._set_update_buttons(True)
        if not silent:
            self._set_status("Проверяю обновления…")
        try:
            self.update_status_label.configure(text="Проверяю обновления…",
                                               fg=ui.MUTED)
        except (AttributeError, tk.TclError):
            pass

        def work():
            try:
                info = updater.check(source, APP_VERSION)
                self.q.put(("launcher_update", info))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("launcher_update_error", (str(exc), silent)))

        threading.Thread(target=work, daemon=True).start()

    def _on_launcher_update(self, info: dict) -> None:
        self._launcher_update_busy = False
        self._launcher_update = info
        silent = bool(getattr(self, "_launcher_update_silent", False))
        available = bool(info.get("available"))
        if available:
            text = "Доступна версия %s (у вас %s)" % (info.get("version"),
                                                     APP_VERSION)
            self._log("Обновление лаунчера: доступна версия %s"
                      % info.get("version"))
            if not silent:
                self._set_status("Доступно обновление %s" % info.get("version"),
                                 ui.ACCENT)
        else:
            text = "Версия %s — последняя" % APP_VERSION
            if not silent:
                self._set_status("Обновлений нет", ui.SUCCESS)
        try:
            self.update_status_label.configure(
                text=text, fg=ui.ACCENT if available else ui.SUCCESS)
        except (AttributeError, tk.TclError):
            pass
        self._set_update_buttons(False)
        if not silent:
            if available:
                notes = str(info.get("notes") or "").strip()
                question = ("Доступна версия %s (у вас %s).\nСкачать и "
                            "установить сейчас?" % (info.get("version"),
                                                    APP_VERSION))
                if notes:
                    question += "\n\n" + notes
                if messagebox.askyesno("Обновление лаунчера", question):
                    self._install_launcher_update()
            else:
                messagebox.showinfo("Обновления",
                                    "У вас последняя версия (%s)." % APP_VERSION)

    def _on_launcher_update_error(self, text: str, silent: bool) -> None:
        self._launcher_update_busy = False
        self._set_update_buttons(False)
        try:
            self.update_status_label.configure(
                text="Не удалось проверить обновления: " + text[:80],
                fg=ui.DANGER)
        except (AttributeError, tk.TclError):
            pass
        if not silent:
            self._set_status("Ошибка проверки обновлений", ui.DANGER)
            self._log("Обновления: " + text)
            messagebox.showerror("Обновления", text)

    def _install_launcher_update(self) -> None:
        info = self._launcher_update or {}
        if self._launcher_update_busy or not info.get("available"):
            return
        url = info.get("url") or ""
        sha = info.get("sha256") or ""
        if not url or not sha:
            messagebox.showerror("Обновление лаунчера",
                                 "В release.json не хватает ссылки на архив "
                                 "или sha256.")
            return
        if not messagebox.askyesno(
                "Обновление лаунчера",
                "Скачать и установить версию %s?\nЛаунчер закроется и "
                "перезапустится автоматически." % info.get("version")):
            return
        self._launcher_update_busy = True
        self._launcher_update_silent = False
        self._set_update_buttons(True)
        self.progress.set(0)
        self.percent_var.set("0%")
        self._set_status("Скачиваю обновление %s…" % info.get("version"))
        self._log("Загрузка обновления %s…" % info.get("version"))

        def work():
            root = tempfile.mkdtemp(prefix="mc-update-stage-")
            try:
                archive = updater.download(
                    url, Path(root) / "update.zip", sha,
                    progress=lambda done, total: self.q.put(
                        ("launcher_update_progress", (done, total))))
                staging = Path(root) / "files"
                updater.safe_extract(archive, staging)
                if not (staging / "main.py").is_file() and not \
                        (staging / "MC Launcher.exe").is_file():
                    raise updater.UpdateError(
                        "В архиве обновления нет файлов лаунчера.")
                self.q.put(("launcher_update_ready",
                            (root, str(staging))))
            except Exception as exc:  # noqa: BLE001
                shutil.rmtree(root, ignore_errors=True)
                self.q.put(("launcher_update_error", (str(exc), False)))

        threading.Thread(target=work, daemon=True).start()

    def _on_launcher_update_progress(self, done: int, total: int) -> None:
        if total > 0:
            fraction = min(1.0, done / float(total))
            self.progress.set(fraction)
            self.percent_var.set("%d%%" % int(fraction * 100))
            self._set_status("Скачиваю обновление… %.1f / %.1f МБ"
                             % (done / 1048576.0, total / 1048576.0))

    def _on_launcher_update_ready(self, root: str, staging: str) -> None:
        self._launcher_update_busy = False
        try:
            updater.apply_update(staging, APP_DIR, os.getpid())
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(root, ignore_errors=True)
            self._on_launcher_update_error(
                "Не удалось запустить установку обновления: %s" % exc,
                False)
            return
        self.progress.set(1.0)
        self.percent_var.set("100%")
        self._set_status("Устанавливаю обновление — лаунчер перезапустится…",
                         ui.ACCENT)
        self._log("Обновление загружено, перезапуск лаунчера…")
        self.after(700, self._on_close)

    def _make_scroll(self, parent):
        holder = tk.Frame(parent, bg=ui.BG)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        canvas = tk.Canvas(holder, bg=ui.BG, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(holder, orient="vertical",
                               command=canvas.yview,
                               style="Vertical.TScrollbar")
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)
        inner = tk.Frame(canvas, bg=ui.BG)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def sync(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def on_canvas(event):
            canvas.itemconfigure(window, width=event.width)
            if inner.winfo_reqheight() > event.height:
                scroll.grid()
            else:
                scroll.grid_remove()

        inner.bind("<Configure>", sync)
        canvas.bind("<Configure>", on_canvas)
        canvas.bind("<MouseWheel>", self._scroll_wheel(canvas), add="+")
        return holder, inner, canvas

    @staticmethod
    def _scroll_wheel(canvas):
        def wheel(event):
            canvas.yview_scroll(int(-event.delta / 120), "units")
        return wheel

    def _bind_wheel_tree(self, widget, canvas) -> None:
        wheel = self._scroll_wheel(canvas)
        widget.bind("<MouseWheel>", wheel, add="+")
        for child in widget.winfo_children():
            self._bind_wheel_tree(child, canvas)

    def _update_mods_chip(self) -> None:
        label = getattr(self, "mods_chip", None)
        if label is None:
            return
        version = self.ver_var.get() or "версия не выбрана"
        loader = self._loader_label()
        source = "CurseForge" if self.mod_source == "curseforge" else "Modrinth"
        try:
            label.configure(text="%s • %s • %s" % (source, version, loader))
        except tk.TclError:
            pass

    def _on_mod_tab(self) -> None:
        self._show_mod_tab(self.mod_tab_var.get())

    def _select_mod_source(self, source: str) -> None:
        source = "curseforge" if source == "curseforge" else "modrinth"
        changed = source != self.mod_source
        self.mod_source = source
        self._update_mod_source_ui()
        if changed:
            self.mod_search_seq += 1
            self.mod_hits = []
            self.mod_offset = 0
            self.mod_total = 0
            self._mod_search_key = None
            self._destroy_mod_more()
            for child in self.mod_results.winfo_children():
                child.destroy()
            self._mod_buttons.clear()
        if self.mod_tab_var.get() != "search":
            self.mod_tab_var.set("search")
            self._show_mod_tab("search")
        if source == "curseforge" and not curseforge.has_key():
            self._show_cf_setup()
            self._set_status("CurseForge: добавьте API-ключ")
            return
        if not self.ver_var.get().strip():
            self._set_status("Сначала выберите версию Minecraft")
            return
        self._search_mods()

    def _update_mod_source_ui(self) -> None:
        for key, tile in self.mod_source_tiles.items():
            tile.set_active(key == self.mod_source)
        self._update_mods_chip()
        if self.mod_source == "curseforge":
            self.mod_tabs.set_label("search", "Поиск CurseForge")
            self.mod_placeholder.configure(
                text="Например: JEI, Create, JourneyMap")
            hint = ("Ключ сохранён" if curseforge.has_key()
                    else "Нужен API-ключ CurseForge")
        else:
            self.mod_tabs.set_label("search", "Поиск Modrinth")
            self.mod_placeholder.configure(
                text="Например: Sodium, Iris, Fabric API")
            hint = "Работает без ключа"
        try:
            self.mod_source_hint.configure(text=hint)
        except tk.TclError:
            pass
        try:
            if self.mod_source == "curseforge" and curseforge.has_key():
                self.cf_change_btn.pack(fill="x", padx=4, pady=(6, 0))
            else:
                self.cf_change_btn.pack_forget()
        except tk.TclError:
            pass
        self._update_mod_placeholder()

    def _edit_cf_key(self) -> None:
        self.mod_hits = []
        self._destroy_mod_more()
        for child in self.mod_results.winfo_children():
            child.destroy()
        self._mod_buttons.clear()
        if self.mod_tab_var.get() != "search":
            self.mod_tab_var.set("search")
            self._show_mod_tab("search")
        self._show_cf_setup()
        try:
            if self.cf_key_entry is not None:
                self.cf_key_entry.focus_set()
        except tk.TclError:
            pass

    def _show_cf_setup(self) -> None:
        self.mod_search_seq += 1
        inner = getattr(self, "mod_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        self._mod_buttons.clear()
        try:
            self.mod_results_canvas.yview_moveto(0)
        except tk.TclError:
            pass
        card = ui.Card(inner, height=270, padding=18, bg=ui.BG)
        card.pack(fill="x", padx=2, pady=(4, 8))
        body = card.body
        body.columnconfigure(0, weight=1)
        tk.Label(body, text="Подключение CurseForge", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(12, "bold"), anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="w")
        text = (
            "1. Откройте консоль CurseForge и войдите в аккаунт.\n"
            "2. Создайте API-ключ (достаточно бесплатного).\n"
            "3. Вставьте ключ ниже — он сохранится в config.json локально.")
        tk.Label(body, text=text, bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(9), justify="left", anchor="w",
                 wraplength=460).grid(row=1, column=0, columnspan=2,
                                      sticky="w", pady=(8, 10))
        self.cf_key_var.set(self.cfg.get("curseforge_api_key") or "")
        self.cf_key_entry = ttk.Entry(body, textvariable=self.cf_key_var,
                                      font=ui.font(10), show="•")
        self.cf_key_entry.grid(row=2, column=0, sticky="ew", ipady=3)
        self.cf_key_entry.bind("<Return>", lambda _e: self._save_cf_key())
        save = ui.RoundedButton(
            body, text="Сохранить и искать", height=34, width=172,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._save_cf_key)
        save.grid(row=2, column=1, padx=(10, 0))
        links = tk.Frame(body, bg=ui.CARD)
        links.grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))
        open_btn = ttk.Button(links, text="Открыть консоль ключей",
                              command=self._open_cf_console)
        open_btn.pack(side="left")
        tk.Label(links, text="Ключ нужен только для CurseForge; "
                             "Modrinth работает без него.",
                 bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8)).pack(
            side="left", padx=(12, 0))
        card.fit_height()

    def _save_cf_key(self) -> None:
        key = self.cf_key_var.get().strip()
        if not key:
            messagebox.showwarning(
                "CurseForge", "Вставьте API-ключ CurseForge.")
            return
        self.cfg["curseforge_api_key"] = key
        curseforge.configure(key)
        self._save_config()
        self._update_mod_source_ui()
        self._log("Сохранён API-ключ CurseForge")
        self._set_status("Ключ CurseForge сохранён", ui.SUCCESS)
        self._search_mods()

    @staticmethod
    def _open_cf_console() -> None:
        webbrowser.open("https://console.curseforge.com/?#/api-keys")

    def _show_mod_error(self, text: str) -> None:
        if self.mod_hits:
            return
        inner = getattr(self, "mod_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        card = ui.Card(inner, height=130, padding=16, bg=ui.BG)
        card.pack(fill="x", padx=2, pady=(4, 8))
        body = card.body
        body.columnconfigure(0, weight=1)
        title = ("CurseForge" if self.mod_source == "curseforge"
                 else "Modrinth")
        tk.Label(body, text="%s недоступен" % title, bg=ui.CARD,
                 fg=ui.DANGER, font=ui.font(11, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w")
        tk.Label(body, text=text, bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(9), anchor="w", justify="left",
                 wraplength=460).grid(row=1, column=0, sticky="w",
                                      pady=(6, 8))
        ttk.Button(body, text="Повторить",
                   command=self._search_mods).grid(row=2, column=0,
                                                   sticky="w")
        card.fit_height()

    def _show_mod_tab(self, name: str) -> None:
        if name == "installed":
            self.mod_toolbar.grid_remove()
            self.mod_search_pane.grid_remove()
            self.mod_installed_pane.grid()
            self._refresh_installed()
        else:
            self.mod_installed_pane.grid_remove()
            self.mod_search_pane.grid()
            self.mod_toolbar.grid()

    def _on_mods_open(self) -> None:
        self._refresh_installed()
        self._update_mod_source_ui()
        version = self.ver_var.get().strip()
        if not version:
            if not self.mod_hits:
                self._set_status("Сначала выберите версию Minecraft")
            return
        if self.mod_source == "curseforge" and not curseforge.has_key():
            self._show_cf_setup()
            return
        key = (self.mod_source, version,
               self.loader if self._is_modded() else "")
        if not self.mod_hits or key != self._mod_search_key:
            self._search_mods()

    def _reset_mods_cache(self) -> None:
        self.installed_mods = []
        self.installed_ids = set()
        self.installed_loaded = False
        self._mods_scanning = False
        self._mods_rescan = False
        self.mod_updates = {}
        self._updates_checking = False
        self._updates_scan_target = ""
        try:
            self.update_all_btn.grid_remove()
        except (AttributeError, tk.TclError):
            pass

    def _mods_dir(self) -> Path:
        return self._instance_dir() / "mods"

    def _mod_icons_dir(self) -> Path:
        return self._game_root() / "launcher" / "mod_icons"

    def _update_mod_placeholder(self) -> None:
        placeholder = getattr(self, "mod_placeholder", None)
        if placeholder is None:
            return
        try:
            focused = self.focus_get() is self.mod_entry
        except (tk.TclError, KeyError):
            focused = False
        if self.mod_query_var.get() or focused:
            placeholder.place_forget()
        else:
            placeholder.place(x=8, rely=0.5, anchor="w")

    def _open_mods_folder(self) -> None:
        path = self._mods_dir()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    # -- поиск ---------------------------------------------------------------
    def _mod_sort_key(self) -> str:
        label = self.mod_sort_var.get()
        for key, text in modrinth.SORTS:
            if text == label:
                return key
        return "relevance"

    def _search_mods(self, append: bool = False) -> None:
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия",
                                   "Сначала выберите версию Minecraft")
            self._show("home")
            return
        source = self.mod_source
        if source == "curseforge" and not curseforge.has_key():
            self._show_cf_setup()
            self._set_status("CurseForge: добавьте API-ключ")
            return
        loader = self.loader if self._is_modded() else ""
        query = self.mod_query_var.get().strip()
        offset = self.mod_offset if append else 0
        sort = self._mod_sort_key()
        self.mod_search_seq += 1
        seq = self.mod_search_seq
        if not append:
            self.mod_offset = 0
        self._mod_search_key = (source, version, loader)
        self._set_status("Ищу моды на %s…"
                         % ("CurseForge" if source == "curseforge"
                            else "Modrinth"))

        def work():
            try:
                if source == "curseforge":
                    hits, total = curseforge.search(
                        query, version, loader, offset, 20, sort)
                else:
                    hits, total = modrinth.search(query, version, loader,
                                                  offset, 20, sort)
                icons = modrinth.fetch_icons(hits, self._mod_icons_dir())
                self.q.put(("mod_search", (seq, hits, total, icons, append)))
            except (modrinth.ModrinthError, curseforge.CurseForgeError) as exc:
                self.q.put(("mod_search_error", (seq, str(exc))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mod_search_error",
                            (seq, "Ошибка поиска: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_mod_search(self, seq, hits, total, icons, append) -> None:
        if seq != self.mod_search_seq:
            return
        self.mod_total = total
        self._mod_icons.update(icons)
        if not append:
            self.mod_hits = []
            self._destroy_mod_more()
        self.mod_hits.extend(hits)
        self._draw_mod_rows(hits, icons, append)
        self.mod_offset = len(self.mod_hits)
        self._update_mod_more()
        self._set_status("Найдено модов: %d" % total)

    def _draw_mod_rows(self, hits, icons, append) -> None:
        if not append:
            for child in self.mod_results.winfo_children():
                child.destroy()
            self._mod_buttons.clear()
            try:
                self.mod_results_canvas.yview_moveto(0)
            except tk.TclError:
                pass
        for hit in hits:
            self._draw_mod_row(hit, icons.get(hit.get("project_id")))

    def _draw_mod_row(self, hit, icon_path) -> None:
        row = ui.Card(self.mod_results, height=106, padding=12, bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)

        slug = hit.get("slug") or hit.get("project_id") or ""
        title_text = hit.get("title") or slug
        icon = None
        if icon_path:
            try:
                image = tk.PhotoImage(file=str(icon_path))
                self._mod_icon_images[slug] = image
                icon = tk.Label(body, image=image, bg=ui.CARD)
            except tk.TclError:
                icon = None
        if icon is None:
            icon = ui.Avatar(body, letter=title_text[:1], size=44,
                             bg=ui.CARD)
        icon.grid(row=0, column=0, rowspan=3, padx=(0, 12))

        tk.Label(body, text=title_text, bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold"), anchor="w").grid(
            row=0, column=1, sticky="w")
        description = tk.Label(body, text=hit.get("description") or "",
                               bg=ui.CARD, fg=ui.MUTED, font=ui.font(8),
                               anchor="w", justify="left", wraplength=420)
        description.grid(row=1, column=1, sticky="w", pady=(2, 0))

        def on_resize(event):
            description.configure(wraplength=max(200, event.width - 280))

            def fit():
                try:
                    row.fit_height()
                except tk.TclError:
                    pass

            row.after_idle(fit)

        row.bind("<Configure>", on_resize, add="+")

        meta_bits = []
        downloads = int(hit.get("downloads") or 0)
        if downloads:
            meta_bits.append("%s загрузок" % self._format_count(downloads))
        if hit.get("author"):
            meta_bits.append(str(hit["author"]))
        categories = {str(item).lower()
                      for item in (hit.get("categories") or [])}
        for key in MODDED_LOADERS:
            if key in categories:
                meta_bits.append(core.LOADER_NAMES[key])
                break
        tk.Label(body, text=" • ".join(meta_bits), bg=ui.CARD, fg=ui.SUBTLE,
                 font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))

        text, enabled = self._mod_button_state(slug)
        button = ui.RoundedButton(body, text=text, height=34, width=122,
                                  bg=ui.CARD,
                                  command=lambda h=hit: self._install_mod(h))
        button.grid(row=0, column=2, rowspan=3, sticky="e", padx=(12, 0))
        if not enabled:
            button.set_enabled(False)
        self._mod_buttons[slug] = (button, hit)
        self._bind_wheel_tree(row, self.mod_results_canvas)

    def _mod_button_state(self, slug: str):
        if not self._is_modded():
            return "Нужен загрузчик", False
        if (slug or "").lower() in self.installed_ids:
            return "Переустановить", True
        return "Установить", True

    def _update_mod_buttons(self) -> None:
        for slug, (button, _hit) in list(self._mod_buttons.items()):
            try:
                text, enabled = self._mod_button_state(slug)
                button.set_text(text)
                button.set_enabled(enabled)
            except tk.TclError:
                pass

    def _destroy_mod_more(self) -> None:
        more = self._mod_more
        self._mod_more = None
        if more is not None:
            try:
                more.destroy()
            except tk.TclError:
                pass

    def _update_mod_more(self) -> None:
        self._destroy_mod_more()
        if self.mod_offset >= self.mod_total or not self.mod_hits:
            return
        self._mod_more = ttk.Button(self.mod_results, text="Показать ещё",
                                    command=lambda: self._search_mods(True))
        self._mod_more.pack(pady=(2, 12))
        self._bind_wheel_tree(self._mod_more, self.mod_results_canvas)

    @staticmethod
    def _mods_word(count: int) -> str:
        if count % 10 == 1 and count % 100 != 11:
            return "мод"
        if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
            return "мода"
        return "модов"

    @staticmethod
    def _short_text(text: str, limit: int) -> str:
        if len(text) <= limit:
            return text
        half = (limit - 1) // 2
        return text[:half] + "…" + text[-(limit - 1 - half):]

    @staticmethod
    def _format_count(value: int) -> str:
        if value >= 1000000000:
            return "%.1f млрд" % (value / 1000000000.0)
        if value >= 1000000:
            return "%.1f млн" % (value / 1000000.0)
        if value >= 1000:
            return "%.1f тыс." % (value / 1000.0)
        return str(value)

    # -- установка -----------------------------------------------------------
    def _install_mod(self, hit) -> None:
        if not self._is_modded():
            messagebox.showwarning(
                "Моды", "Моды требуют Fabric, Quilt, Forge или NeoForge.\n"
                        "Выберите загрузчик на главной и версию Minecraft.")
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        slug = (hit.get("slug") or hit.get("project_id") or "").lower()
        hit = dict(hit)
        hit["_reinstall"] = slug in self.installed_ids
        if hit["_reinstall"] and not messagebox.askyesno(
                "Мод установлен",
                "«%s» уже установлен.\nПереустановить его?"
                % (hit.get("title") or slug)):
            return
        self._set_status("Проверяю «%s»…" % (hit.get("title") or slug))
        loader = self.loader
        source = hit.get("source") or "modrinth"

        def work():
            try:
                if source == "curseforge":
                    plan = curseforge.resolve(hit["project_id"], version,
                                              loader, root=hit)
                else:
                    plan = modrinth.resolve(hit["project_id"], version, loader,
                                            root=hit)
                self.q.put(("mod_plan", (hit, plan)))
            except (modrinth.ModrinthError, curseforge.CurseForgeError) as exc:
                self.q.put(("mod_error", (hit, str(exc))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mod_error", (hit, "Ошибка: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_mod_plan(self, hit, plan: list) -> None:
        if not plan:
            return
        mods_dir = self._mods_dir()
        try:
            current = {m["id"].lower() for m in modrinth.installed_mods(mods_dir)
                       if m["id"]}
        except Exception:  # noqa: BLE001
            current = set()
        dependencies = [entry for entry in plan[1:]
                        if not (entry["slug"]
                                and entry["slug"].lower() in current)]
        if dependencies:
            lines = []
            for entry in dependencies[:10]:
                number = entry["version"].get("version_number") or ""
                lines.append("• %s%s" % (entry["title"],
                                         (" " + number) if number else ""))
            if len(dependencies) > 10:
                lines.append("• …")
            if not messagebox.askyesno(
                    "Зависимости",
                    "Для «%s» нужны обязательные моды:\n\n%s\n\n"
                    "Установить их вместе с модом?"
                    % (hit.get("title") or "", "\n".join(lines))):
                self._set_status("Установка отменена")
                return
        plan = [plan[0]] + dependencies
        self._set_status("Скачиваю «%s»…" % (hit.get("title") or ""))

        def work():
            try:
                if hit.get("_reinstall"):
                    removed = modrinth.remove_project(
                        mods_dir, hit.get("slug") or "")
                    if removed:
                        self.q.put(("log", "Удалена старая версия: %s"
                                           % hit.get("title")))
                if hit.get("source") == "curseforge":
                    installed = curseforge.install_plan(
                        plan, mods_dir,
                        log=lambda line: self.q.put(("log", line)))
                else:
                    installed = modrinth.install_plan(
                        plan, mods_dir,
                        log=lambda line: self.q.put(("log", line)))
                self.q.put(("mod_installed", (hit, plan, installed)))
            except (modrinth.ModrinthError, curseforge.CurseForgeError) as exc:
                self.q.put(("mod_error", (hit, str(exc))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mod_error", (hit, "Ошибка: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_mod_installed(self, hit, plan: list, installed: list) -> None:
        if installed:
            names = ", ".join(entry["title"] for entry in installed)
            self._log("Установлены моды: " + names)
            self._set_status("Установлено: %s ✔" % (hit.get("title") or ""),
                             ui.SUCCESS)
        else:
            self._set_status("«%s» уже установлен"
                             % (hit.get("title") or ""))
        self._refresh_installed()

    # -- установленные -------------------------------------------------------
    def _refresh_installed(self) -> None:
        if self._mods_scanning:
            self._mods_rescan = True
            return
        self._mods_scanning = True
        self._mods_scan_target = str(self._mods_dir())

        def work():
            mods_dir = self._mods_dir()
            target = str(mods_dir)
            try:
                mods = modrinth.installed_mods(mods_dir)
                self.q.put(("mods_installed", (mods, target)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mods_installed_error", str(exc)))
                return
            try:
                icons = self._load_installed_icons(mods)
                if icons:
                    self.q.put(("mods_installed_icons", (icons, target)))
            except Exception:  # noqa: BLE001 - иконки не критичны
                pass

        threading.Thread(target=work, daemon=True).start()

    def _load_installed_icons(self, mods: list) -> dict:
        """Подтягивает иконки установленных модов, кэшируя по файлу."""
        result = {}
        missing = []
        for mod in mods:
            key = self._mod_key(mod["path"])
            try:
                stat = os.stat(mod["path"])
            except OSError:
                continue
            cached = self._installed_icon_cache.get(key)
            if cached and cached[0] == stat.st_mtime \
                    and cached[1] == stat.st_size:
                if cached[2]:
                    result[key] = cached[2]
                continue
            missing.append((key, mod, stat))
        if not missing:
            return result
        fetched = modrinth.installed_icons(
            [mod for _key, mod, _stat in missing], self._mod_icons_dir())
        for key, mod, stat in missing:
            icon = fetched.get(str(mod["path"]))
            self._installed_icon_cache[key] = (stat.st_mtime, stat.st_size,
                                               icon)
            if icon:
                result[key] = icon
        return result

    def _render_stored_mods(self) -> None:
        if self.mod_hits:
            self._draw_mod_rows(list(self.mod_hits), self._mod_icons, False)
            self._update_mod_more()
        if self.installed_loaded:
            self._render_installed()

    @staticmethod
    def _mod_key(path) -> str:
        return os.path.normcase(os.path.abspath(str(path)))

    def _update_all_visibility(self) -> None:
        button = getattr(self, "update_all_btn", None)
        if button is None:
            return
        try:
            if self.mod_updates:
                button.grid()
            else:
                button.grid_remove()
        except tk.TclError:
            pass

    def _render_installed(self) -> None:
        inner = getattr(self, "mod_installed_results", None)
        if inner is None:
            return
        for child in inner.winfo_children():
            child.destroy()
        self._update_all_visibility()
        if not self.installed_mods:
            tk.Label(inner, text="Модов пока нет — найдите их во вкладке "
                                 "«Поиск Modrinth».",
                     bg=ui.BG, fg=ui.MUTED, font=ui.font(9)).pack(
                anchor="w", padx=4, pady=10)
            return
        for mod in self.installed_mods:
            update = self.mod_updates.get(self._mod_key(mod["path"]))
            self._draw_installed_row(inner, mod, update)

    def _draw_installed_row(self, parent, mod: dict, update=None) -> None:
        row = ui.Card(parent, height=132 if update else 100, padding=12,
                      bg=ui.BG)
        row.pack(fill="x", pady=(0, 8), padx=2)
        body = row.body
        body.columnconfigure(1, weight=1)

        icon = None
        key = self._mod_key(mod["path"])
        icon_path = self._installed_icons.get(key)
        if icon_path:
            try:
                image = tk.PhotoImage(file=str(icon_path))
                self._mod_icon_images["installed:" + key] = image
                icon = tk.Label(body, image=image, bg=ui.CARD)
            except (tk.TclError, OSError):
                icon = None
        if icon is None:
            icon = ui.Avatar(body, letter=(mod["name"] or "?")[:1], size=42,
                             bg=ui.CARD)
        icon.grid(row=0, column=0, rowspan=3, padx=(0, 12))
        tk.Label(body, text=self._short_text(mod["name"], 52), bg=ui.CARD,
                 fg=ui.FG, font=ui.font(10, "bold"), anchor="w").grid(
            row=0, column=1, sticky="w")
        meta = []
        if mod["version"]:
            meta.append("v" + mod["version"])
        if mod["id"]:
            meta.append(mod["id"])
        meta.append("включён" if mod["enabled"] else "отключён")
        if update:
            meta.append("обновление")
        tk.Label(body, text=" • ".join(meta), bg=ui.CARD,
                 fg=ui.ACCENT if update else
                 (ui.SUCCESS if mod["enabled"] else ui.MUTED),
                 font=ui.font(8), anchor="w").grid(
            row=1, column=1, sticky="w", pady=(2, 0))
        tk.Label(body, text=self._short_text(mod["filename"], 64), bg=ui.CARD,
                 fg=ui.SUBTLE, font=ui.font(8), anchor="w").grid(
            row=2, column=1, sticky="w", pady=(2, 0))
        if update:
            version = update.get("version_new") or ""
            tk.Label(body, text="Доступна версия " + version if version
                     else "Доступно обновление", bg=ui.CARD, fg=ui.ACCENT,
                     font=ui.font(8, "bold"), anchor="w").grid(
                row=3, column=1, sticky="w", pady=(2, 0))

        actions = tk.Frame(body, bg=ui.CARD)
        actions.grid(row=0, column=2, rowspan=4, sticky="e", padx=(12, 0))
        if update:
            refresh = ui.RoundedButton(
                actions, text="Обновить", height=28, width=104, bg=ui.CARD,
                font_=ui.font(8, "bold"),
                command=lambda m=mod, u=update: self._update_mod(m, u))
            refresh.pack(anchor="e", pady=(0, 4))
        toggle = ui.RoundedButton(
            actions, text="Отключить" if mod["enabled"] else "Включить",
            height=28, width=104, bg=ui.CARD, fill=ui.CARD_SOFT,
            hover=ui.CARD_HOVER, fg=ui.FG,
            font_=ui.font(8, "bold"),
            command=lambda m=mod: self._toggle_mod(m))
        toggle.pack(anchor="e", pady=(0, 3))
        delete = tk.Label(actions, text="Удалить", bg=ui.CARD, fg=ui.DANGER,
                          font=ui.font(8), cursor="hand2")
        delete.pack(anchor="e")
        delete.bind("<Button-1>", lambda _e, m=mod: self._delete_mod(m))
        self._bind_wheel_tree(row, self.mod_installed_canvas)

    def _toggle_mod(self, mod: dict) -> None:
        enabled = not mod["enabled"]
        try:
            modrinth.set_enabled(mod["path"], enabled)
        except OSError as exc:
            messagebox.showerror("Моды", "Не удалось переименовать файл:\n%s"
                                % exc)
            return
        self._log(("Включён: " if enabled else "Отключён: ") + mod["name"])
        self._set_status("Мод %s" % ("включён" if enabled else "отключён"),
                         ui.SUCCESS)
        self._refresh_installed()

    def _delete_mod(self, mod: dict) -> None:
        if not messagebox.askyesno(
                "Удалить мод",
                "Удалить «%s»?\nФайл будет удалён из папки mods."
                % mod["name"]):
            return
        try:
            Path(mod["path"]).unlink()
        except OSError as exc:
            messagebox.showerror("Моды", "Не удалось удалить файл:\n%s" % exc)
            return
        self.mod_updates.pop(self._mod_key(mod["path"]), None)
        self._log("Удалён мод: " + mod["name"])
        self._set_status("Мод удалён", ui.SUCCESS)
        self._refresh_installed()

    # -- обновления модов ----------------------------------------------------
    def _check_mod_updates(self) -> None:
        if self._updates_checking:
            return
        if not self.installed_loaded:
            self._refresh_installed()
            self._set_status("Сначала дождитесь сканирования модов…")
            return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия",
                                   "Сначала выберите версию Minecraft")
            return
        if not self.installed_mods:
            self._set_status("В папке модов пока пусто")
            return
        loader = self.loader if self._is_modded() else ""
        paths = [mod["path"] for mod in self.installed_mods]
        target = str(self._mods_dir())
        self._updates_checking = True
        self._updates_scan_target = target
        try:
            self.mod_check_btn.configure(state="disabled", text="Проверяю…")
        except tk.TclError:
            pass
        self._set_status("Проверяю обновления на Modrinth…")

        def work():
            try:
                entries = modrinth.check_updates(paths, version, loader)
                self.q.put(("mod_updates", (entries, target)))
            except modrinth.ModrinthError as exc:
                self.q.put(("mod_updates_error", (str(exc), target)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("mod_updates_error",
                            ("Ошибка проверки: %s" % exc, target)))

        threading.Thread(target=work, daemon=True).start()

    def _update_mod(self, mod: dict, update: dict) -> None:
        if self._mods_updating:
            return
        self._mods_updating = True
        target = str(self._mods_dir())
        self._set_status("Обновляю «%s»…" % mod["name"])

        def work():
            done, errors = [], []
            try:
                modrinth.update_mod(
                    update, Path(target),
                    log=lambda line: self.q.put(("log", line)))
                done.append(update)
            except Exception as exc:  # noqa: BLE001
                errors.append((mod["name"], str(exc)))
            self.q.put(("mods_updated", (done, errors)))

        threading.Thread(target=work, daemon=True).start()

    def _update_all_mods(self) -> None:
        if self._mods_updating or not self.mod_updates:
            return
        entries = list(self.mod_updates.values())
        if not messagebox.askyesno(
                "Обновления",
                "Обновить %d %s?\nСтарые файлы будут заменены."
                % (len(entries), self._mods_word(len(entries)))):
            return
        self._mods_updating = True
        target = str(self._mods_dir())
        self._set_status("Обновляю моды: %d…" % len(entries))

        def work():
            done, errors = [], []
            for entry in entries:
                try:
                    modrinth.update_mod(
                        entry, Path(target),
                        log=lambda line: self.q.put(("log", line)))
                    done.append(entry)
                except Exception as exc:  # noqa: BLE001
                    errors.append((entry.get("name") or "мод", str(exc)))
            self.q.put(("mods_updated", (done, errors)))

        threading.Thread(target=work, daemon=True).start()

    def _on_mods_updated(self, done: list, errors: list) -> None:
        self._mods_updating = False
        for entry in done:
            self.mod_updates.pop(self._mod_key(entry["path"]), None)
        if done:
            self._log("Обновлены моды: "
                      + ", ".join(str(entry.get("name") or "")
                                  for entry in done))
            self._set_status("Обновлено модов: %d ✔" % len(done), ui.SUCCESS)
        if errors:
            self._set_status("Не удалось обновить: %d" % len(errors), ui.DANGER)
            messagebox.showerror(
                "Обновление модов",
                "Не удалось обновить:\n\n" + "\n".join(
                    "• %s — %s" % (name, text) for name, text in errors))
        if not done and not errors:
            self._set_status("Обновлений нет")
        self._render_installed()
        self._refresh_installed()

    # ------------------------------------------------------------------- AI --
    def _build_ai(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        header = self._page_header(
            page, "ИИ-сборка",
            "Опишите сборку — ИИ подберёт моды, лаунчер проверит совместимость")
        chip = tk.Frame(header, bg=ui.CARD, padx=12, pady=8)
        chip.grid(row=0, column=1, sticky="e")
        self.ai_chip = tk.Label(chip, text="", bg=ui.CARD, fg=ui.MUTED,
                                font=ui.font(8))
        self.ai_chip.pack(anchor="e")

        holder, inner, canvas = self._make_scroll(page)
        holder.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 18))
        inner.columnconfigure(0, weight=1)
        self.ai_canvas = canvas

        # --- подключение ----------------------------------------------------
        conn = ui.Card(inner, height=286, padding=16, bg=ui.BG)
        conn.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.ai_conn_card = conn
        body = conn.body
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        head = tk.Frame(body, bg=ui.CARD)
        head.grid(row=0, column=0, columnspan=2, sticky="ew")
        head.columnconfigure(0, weight=1)
        tk.Label(head, text="Подключение ИИ", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        tk.Label(head, text="ключ хранится локально (DPAPI)",
                 bg=ui.CARD, fg=ui.SUBTLE,
                 font=ui.font(8)).grid(row=0, column=1, sticky="e")

        tk.Label(body, text="Провайдер", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(8)).grid(row=1, column=0, sticky="w",
                                       pady=(12, 4))
        tk.Label(body, text="Модель", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(8)).grid(row=1, column=1, sticky="w",
                                       padx=(12, 0), pady=(12, 4))
        self.ai_provider_combo = ttk.Combobox(
            body, textvariable=self.ai_provider_var, state="readonly",
            values=[ai_builder.provider_label(key)
                    for key in ai_builder.PROVIDER_ORDER],
            font=ui.font(9))
        self.ai_provider_combo.grid(row=2, column=0, sticky="ew", ipady=2)
        self.ai_provider_combo.bind("<<ComboboxSelected>>",
                                    lambda _e: self._on_ai_provider_change())
        ttk.Entry(body, textvariable=self.ai_model_var,
                  font=ui.font(9)).grid(row=2, column=1, sticky="ew",
                                        padx=(12, 0), ipady=2)

        tk.Label(body, text="Адрес API (OpenAI-совместимый)", bg=ui.CARD,
                 fg=ui.MUTED, font=ui.font(8)).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(12, 4))
        ttk.Entry(body, textvariable=self.ai_base_var,
                  font=ui.font(9)).grid(row=4, column=0, columnspan=2,
                                        sticky="ew", ipady=2)

        key_head = tk.Frame(body, bg=ui.CARD)
        key_head.grid(row=5, column=0, columnspan=2, sticky="ew",
                      pady=(12, 4))
        key_head.columnconfigure(1, weight=1)
        tk.Label(key_head, text="API-ключ", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(8)).grid(row=0, column=0, sticky="w")
        self.ai_status_label = tk.Label(
            key_head, textvariable=self.ai_status_var, bg=ui.CARD,
            fg=ui.SUBTLE, font=ui.font(8), anchor="e")
        self.ai_status_label.grid(row=0, column=1, sticky="e")

        key_row = tk.Frame(body, bg=ui.CARD)
        key_row.grid(row=6, column=0, columnspan=2, sticky="ew")
        key_row.columnconfigure(0, weight=1)
        ttk.Entry(key_row, textvariable=self.ai_key_var, show="*",
                  font=ui.font(9)).grid(row=0, column=0, sticky="ew",
                                        ipady=2)
        self.ai_check_btn = ui.RoundedButton(
            key_row, text="Проверить связь", height=32, width=150,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            bg=ui.CARD, font_=ui.font(8, "bold"), command=self._ai_check)
        self.ai_check_btn.grid(row=0, column=1, padx=(10, 0))

        self.ai_hint = tk.Label(
            body, text=self.ai_conf.get("hint") or "", bg=ui.CARD,
            fg=ui.SUBTLE, font=ui.font(8), wraplength=620,
            justify="left")
        self.ai_hint.grid(row=7, column=0, columnspan=2, sticky="w",
                          pady=(8, 0))
        conn.fit_height()

        # --- запрос ---------------------------------------------------------
        ask = ui.Card(inner, height=300, padding=16, bg=ui.BG)
        ask.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        self.ai_ask_card = ask
        body = ask.body
        body.columnconfigure(0, weight=1)

        ask_head = tk.Frame(body, bg=ui.CARD)
        ask_head.grid(row=0, column=0, sticky="ew")
        ask_head.columnconfigure(0, weight=1)
        tk.Label(ask_head, text="Что за сборка?", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        ai_setup = tk.Label(ask_head, text="Настроить ИИ ↓", bg=ui.CARD,
                            fg=ui.ACCENT, font=ui.font(8, "bold"),
                            cursor="hand2")
        ai_setup.grid(row=0, column=1, sticky="e")
        ai_setup.bind("<Button-1>", lambda _e: self._ai_scroll_to("conn"))
        tk.Label(
            body,
            text="Например: «магия и приключения для слабого ноутбука, "
                 "квесты, новые биомы, без хардкора»",
            bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8), wraplength=620,
            justify="left").grid(row=1, column=0, sticky="w", pady=(2, 8))

        self.ai_prompt = tk.Text(
            body, height=3, wrap="word", bg=ui.CARD_SOFT, fg=ui.FG,
            insertbackground=ui.FG, relief="flat", bd=0, padx=10, pady=8,
            font=ui.font(10), highlightthickness=1,
            highlightbackground=ui.BORDER, highlightcolor=ui.ACCENT)
        self.ai_prompt.grid(row=2, column=0, sticky="ew")
        self._ai_placeholder_active = False
        self._ai_placeholder = ("Опишите сборку: тема, любимые моды, "
                                "для какого ПК…")
        self.ai_prompt.insert("1.0", self._ai_placeholder)
        self._ai_placeholder_active = True
        self.ai_prompt.configure(fg=ui.SUBTLE)
        self.ai_prompt.bind("<FocusIn>", self._ai_prompt_focus_in)
        self.ai_prompt.bind("<FocusOut>", self._ai_prompt_focus_out)

        options = tk.Frame(body, bg=ui.CARD)
        options.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        for index in range(4):
            options.columnconfigure(index, weight=1)

        def option(column: int, title: str, widget) -> None:
            pad = (0 if column == 0 else 8, 0)
            tk.Label(options, text=title, bg=ui.CARD, fg=ui.MUTED,
                     font=ui.font(8)).grid(row=0, column=column, sticky="w",
                                           padx=pad)
            widget.grid(row=1, column=column, sticky="ew", padx=pad,
                        pady=(3, 0))

        self.ai_version_combo = ttk.Combobox(
            options, textvariable=self.ai_version_var, state="readonly",
            values=[], font=ui.font(9))
        option(0, "Версия", self.ai_version_combo)
        self.ai_loader_combo = ttk.Combobox(
            options, textvariable=self.ai_loader_var, state="readonly",
            values=[core.LOADER_NAMES[key] for key in MODDED_LOADERS],
            font=ui.font(9))
        option(1, "Загрузчик", self.ai_loader_combo)
        self.ai_pc_combo = ttk.Combobox(
            options, textvariable=self.ai_pc_var, state="readonly",
            values=list(ai_builder.PC_CHOICES), font=ui.font(9))
        option(2, "Компьютер", self.ai_pc_combo)
        self.ai_count_combo = ttk.Combobox(
            options, textvariable=self.ai_count_var, state="readonly",
            values=[str(value) for value in ai_builder.COUNT_CHOICES],
            width=5, font=ui.font(9))
        option(3, "Модов", self.ai_count_combo)

        actions = tk.Frame(body, bg=ui.CARD)
        actions.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        actions.columnconfigure(0, weight=1)
        self.ai_generate_btn = ui.RoundedButton(
            actions, text="Подобрать моды", height=40, width=190,
            fill=ui.ACCENT, hover=ui.ACCENT_HOVER, fg=ui.ON_ACCENT,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._ai_generate)
        self.ai_generate_btn.grid(row=0, column=1, sticky="e")
        ask.fit_height()

        # --- план -----------------------------------------------------------
        card = ui.Card(inner, height=190, padding=16, bg=ui.BG)
        card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        self.ai_plan_card = card
        body = card.body
        body.columnconfigure(0, weight=1)

        head = tk.Frame(body, bg=ui.CARD)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        tk.Label(head, text="План сборки", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(10, "bold")).grid(row=0, column=0, sticky="w")
        self.ai_plan_chip = tk.Label(head, text="", bg=ui.CARD,
                                     fg=ui.ACCENT, font=ui.font(8, "bold"))
        self.ai_plan_chip.grid(row=0, column=1, sticky="e")

        self.ai_plan_title = tk.Label(
            body, text="", bg=ui.CARD, fg=ui.FG,
            font=ui.font(12, "bold"), anchor="w", justify="left",
            wraplength=600)
        self.ai_plan_title.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.ai_plan_meta = tk.Label(
            body, text="", bg=ui.CARD, fg=ui.SUBTLE,
            font=ui.font(8), anchor="w", justify="left")
        self.ai_plan_meta.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        self.ai_plan_summary = tk.Label(
            body, text="", bg=ui.CARD, fg=ui.MUTED,
            font=ui.font(9), anchor="w", justify="left", wraplength=600)
        self.ai_plan_summary.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self.ai_missing = tk.Label(
            body, text="", bg=ui.CARD, fg=ui.DANGER,
            font=ui.font(8), anchor="w", justify="left", wraplength=600)
        self.ai_missing.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        self.ai_items_frame = tk.Frame(body, bg=ui.CARD)
        self.ai_items_frame.grid(row=5, column=0, sticky="ew", pady=(6, 0))

        footer = tk.Frame(body, bg=ui.CARD)
        footer.grid(row=6, column=0, sticky="ew", pady=(12, 0))
        footer.columnconfigure(0, weight=1)
        self.ai_build_hint = tk.Label(
            footer, text="", bg=ui.CARD, fg=ui.SUBTLE,
            font=ui.font(8), anchor="w")
        self.ai_build_hint.grid(row=0, column=0, sticky="w")
        self.ai_clear_btn = ui.RoundedButton(
            footer, text="Очистить", height=38, width=110,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._ai_clear)
        self.ai_clear_btn.grid(row=0, column=1, padx=(8, 0))
        self.ai_build_btn = ui.RoundedButton(
            footer, text="Собрать сборку", height=38, width=170,
            fill=ui.ACCENT, hover=ui.ACCENT_HOVER, fg=ui.ON_ACCENT,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._ai_build)
        self.ai_build_btn.grid(row=0, column=2, padx=(8, 0))

        self._ai_render_plan()
        if self.ai_plan:
            self._ai_set_busy(False)
        return page

    def _ai_current(self) -> dict:
        return {
            "provider": ai_builder.provider_key(self.ai_provider_var.get()),
            "base_url": self.ai_base_var.get().strip(),
            "model": self.ai_model_var.get().strip(),
            "api_key": self.ai_key_var.get().strip(),
        }

    def _ai_loader_key(self) -> str:
        label = self.ai_loader_var.get()
        for key in MODDED_LOADERS:
            if core.LOADER_NAMES.get(key) == label:
                return key
        return "fabric"

    def _on_ai_open(self) -> None:
        conf = self._ai_current()
        provider = ai_builder.provider_label(conf["provider"])
        model = conf["model"] or "модель не задана"
        try:
            self.ai_chip.configure(text="%s · %s" % (provider, model))
        except tk.TclError:
            pass
        versions = list(self.ver_combo.cget("values") or ()) \
            or list(self.versions)
        if versions:
            try:
                self.ai_version_combo.configure(values=versions)
                current = self.ai_version_var.get()
                if current not in versions:
                    active = self.ver_var.get()
                    self.ai_version_var.set(
                        active if active in versions else versions[0])
            except tk.TclError:
                pass

    def _ai_scroll_to(self, target: str) -> None:
        card = self.ai_conn_card if target == "conn" else self.ai_plan_card
        canvas = getattr(self, "ai_canvas", None)
        if canvas is None:
            return
        try:
            self.update_idletasks()
            box = canvas.bbox("all")
            total = (box[3] - box[1]) if box else 0
            if total <= 1:
                return
            offset = max(0, card.winfo_y() - 6)
            canvas.yview_moveto(offset / float(total))
        except (AttributeError, tk.TclError):
            pass

    def _on_ai_provider_change(self) -> None:
        key = ai_builder.provider_key(self.ai_provider_var.get())
        data = ai_builder.preset(key)
        self.ai_model_var.set(data.get("model") or "")
        self.ai_base_var.set(data.get("base_url") or "")
        try:
            self.ai_hint.configure(text=data.get("hint") or "")
        except tk.TclError:
            pass
        self.ai_status_var.set("Подключение не проверено")
        try:
            self.ai_status_label.configure(fg=ui.SUBTLE)
        except tk.TclError:
            pass
        self._save_config()

    def _ai_set_busy(self, busy: bool) -> None:
        self._ai_busy = busy
        try:
            self.ai_generate_btn.set_enabled(not busy)
            self.ai_generate_btn.set_text(
                "ИИ думает…" if busy else "Подобрать моды")
            self.ai_check_btn.set_enabled(not busy and not self._ai_checking)
            self.ai_clear_btn.set_enabled(not busy and self.ai_plan is not None)
            self.ai_build_btn.set_enabled(
                not busy and bool(self.ai_plan
                                  and self.ai_plan.get("items")))
        except (AttributeError, tk.TclError):
            pass

    def _ai_check(self) -> None:
        if self._ai_busy or self._ai_checking:
            return
        conf = self._ai_current()
        if not ai_builder.ready(conf):
            messagebox.showwarning(
                "ИИ", "Укажите адрес API, модель и ключ (для Ollama ключ "
                      "не нужен).")
            return
        self._save_config()
        self._ai_checking = True
        self.ai_status_var.set("Проверяю подключение…")
        try:
            self.ai_status_label.configure(fg=ui.MUTED)
            self.ai_check_btn.set_enabled(False)
            self.ai_check_btn.set_text("Проверяю…")
        except (AttributeError, tk.TclError):
            pass

        def work():
            try:
                answer = ai_builder.check(conf["base_url"], conf["model"],
                                          conf["api_key"])
                self.q.put(("ai_checked", (True, answer)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("ai_checked", (False, str(exc))))

        threading.Thread(target=work, daemon=True).start()

    def _on_ai_checked(self, ok: bool, text: str) -> None:
        self._ai_checking = False
        try:
            self.ai_check_btn.set_enabled(not self._ai_busy)
            self.ai_check_btn.set_text("Проверить связь")
        except (AttributeError, tk.TclError):
            pass
        if ok:
            self.ai_status_var.set("Подключение работает ✔")
            try:
                self.ai_status_label.configure(fg=ui.SUCCESS)
            except tk.TclError:
                pass
            self._set_status("ИИ подключён", ui.SUCCESS)
            self._log("ИИ: подключение работает (%s)" % text[:80])
        else:
            self.ai_status_var.set("Ошибка подключения")
            try:
                self.ai_status_label.configure(fg=ui.DANGER)
            except tk.TclError:
                pass
            self._set_status("ИИ недоступен", ui.DANGER)
            self._log("ИИ: %s" % text)
            messagebox.showerror("ИИ", text)

    def _ai_prompt_focus_in(self, _event=None) -> None:
        if getattr(self, "_ai_placeholder_active", False):
            self.ai_prompt.delete("1.0", "end")
            self.ai_prompt.configure(fg=ui.FG)
            self._ai_placeholder_active = False

    def _ai_prompt_focus_out(self, _event=None) -> None:
        if not self.ai_prompt.get("1.0", "end-1c").strip():
            self.ai_prompt.delete("1.0", "end")
            self.ai_prompt.insert("1.0", self._ai_placeholder)
            self.ai_prompt.configure(fg=ui.SUBTLE)
            self._ai_placeholder_active = True

    def _ai_prompt_text(self) -> str:
        if getattr(self, "_ai_placeholder_active", False):
            return ""
        return self.ai_prompt.get("1.0", "end-1c").strip()

    def _ai_generate(self) -> None:
        if self._ai_busy or self._ai_checking:
            return
        prompt = self._ai_prompt_text()
        if len(prompt) < 4:
            messagebox.showwarning("ИИ", "Опишите желаемую сборку.")
            return
        version = self.ai_version_var.get().strip()
        if not version:
            messagebox.showwarning("ИИ", "Выберите версию Minecraft.")
            return
        conf = self._ai_current()
        if not ai_builder.ready(conf):
            messagebox.showwarning(
                "ИИ", "Настройте подключение: адрес API, модель и ключ "
                      "(для Ollama ключ не нужен).")
            return
        if self.current_screen != "ai":
            self._show("ai")
        self._save_config()
        loader = self._ai_loader_key()
        try:
            count = int(self.ai_count_var.get())
        except ValueError:
            count = 12
        pc = self.ai_pc_var.get()

        def work():
            try:
                result = ai_builder.plan(
                    prompt, version, loader, pc=pc, count=count,
                    base_url=conf["base_url"], model=conf["model"],
                    api_key=conf["api_key"],
                    progress=lambda text: self.q.put(("ai_progress", text)))
                self.q.put(("ai_plan", result))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("ai_error", str(exc)))

        self._ai_set_busy(True)
        self._set_status("ИИ подбирает моды…")
        thread = threading.Thread(target=work, daemon=True)
        thread.start()

    def _on_ai_plan(self, result: dict) -> None:
        self.ai_plan = result
        self._ai_set_busy(False)
        self._ai_render_plan()
        try:
            self.after(80, lambda: self._ai_scroll_to("plan"))
        except tk.TclError:
            pass
        count = len(result.get("items") or [])
        missing = len(result.get("missing") or [])
        self._set_status("ИИ подобрал модов: %d%s"
                         % (count, (" · не найдено: %d" % missing)
                            if missing else ""),
                         ui.SUCCESS if count else ui.DANGER)
        self._log("ИИ-сборка «%s»: %d модов, %d не найдено"
                  % (result.get("title") or "", count, missing))

    def _on_ai_error(self, text: str) -> None:
        self._ai_set_busy(False)
        self._set_status("ИИ не смог собрать план", ui.DANGER)
        self._log("ИИ: %s" % text)
        messagebox.showerror(
            "ИИ-сборка",
            "Не удалось составить план.\n\n%s\n\nДля Ollama проверьте, что "
            "она запущена и модель скачана." % text)

    def _ai_render_plan(self) -> None:
        frame = getattr(self, "ai_items_frame", None)
        if frame is None:
            return
        for child in frame.winfo_children():
            child.destroy()
        plan = self.ai_plan
        items = (plan or {}).get("items") or []
        missing = (plan or {}).get("missing") or []
        deps = ai_builder.dependency_count(items) if items else 0

        if not plan or not items:
            self.ai_plan_title.configure(text="План пока пуст")
            self.ai_plan_meta.configure(text="")
            self.ai_plan_summary.configure(
                text="Опишите сборку выше и нажмите «Подобрать моды». "
                     "Каждый мод лаунчер проверит на Modrinth.")
            self.ai_missing.configure(text="")
            self.ai_plan_chip.configure(text="")
            self.ai_build_hint.configure(text="")
        else:
            self.ai_plan_title.configure(text=plan.get("title") or "")
            self.ai_plan_meta.configure(
                text="Minecraft %s · %s · %s"
                     % (plan.get("version") or "",
                        self._ai_loader_key().capitalize(),
                        plan.get("pc") or ""))
            summary = plan.get("summary") or ""
            if deps:
                summary = (summary + ("  " if summary else "")
                           + "Зависимости: %d." % deps)
            self.ai_plan_summary.configure(text=summary)
            self.ai_plan_chip.configure(
                text="%d %s" % (len(items),
                                self._mods_word(len(items))))
            if missing:
                names = ", ".join(str(entry.get("name") or "")
                                  for entry in missing[:5])
                more = " и ещё %d" % (len(missing) - 5) \
                    if len(missing) > 5 else ""
                self.ai_missing.configure(
                    text="Не найдено: %s%s" % (names, more))
            else:
                self.ai_missing.configure(text="")
            self.ai_build_hint.configure(
                text="Будет создана новая сборка и установлено %d файлов"
                     % len(ai_builder.merge_install(items)))
            for index, item in enumerate(items):
                self._ai_draw_item(index, item)
        try:
            self.ai_plan_card.fit_height()
        except (AttributeError, tk.TclError):
            pass
        self._ai_set_busy(self._ai_busy)

    def _ai_draw_item(self, index: int, item: dict) -> None:
        row = tk.Frame(self.ai_items_frame, bg=ui.CARD)
        row.pack(fill="x", pady=(6, 0))
        row.columnconfigure(1, weight=1)
        tk.Label(row, text=str(index + 1), bg=ui.CARD_SOFT, fg=ui.ACCENT,
                 font=ui.font(8, "bold"), width=3).grid(
            row=0, column=0, sticky="n", ipady=4)
        text = tk.Frame(row, bg=ui.CARD)
        text.grid(row=0, column=1, sticky="ew", padx=(10, 8))
        tk.Label(text, text=item.get("title") or "", bg=ui.CARD, fg=ui.FG,
                 font=ui.font(9, "bold"), anchor="w").pack(
            fill="x", anchor="w")
        reason = item.get("reason") or "Мод для вашей сборки"
        tk.Label(text, text=reason, bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(8), anchor="w", justify="left",
                 wraplength=400).pack(fill="x", anchor="w")
        side = tk.Frame(row, bg=ui.CARD)
        side.grid(row=0, column=2, sticky="ne")
        if item.get("version"):
            tk.Label(side, text=item["version"], bg=ui.CARD, fg=ui.SUBTLE,
                     font=ui.font(8)).pack(anchor="e")
        remove = tk.Label(side, text="✕", bg=ui.CARD, fg=ui.MUTED,
                          font=ui.font(9, "bold"), cursor="hand2")
        remove.pack(anchor="e", pady=(4, 0))
        remove.bind("<Button-1>",
                    lambda _e, i=index: self._ai_remove_item(i))
        remove.bind("<Enter>", lambda _e: remove.configure(fg=ui.DANGER))
        remove.bind("<Leave>", lambda _e: remove.configure(fg=ui.MUTED))

    def _ai_remove_item(self, index: int) -> None:
        if self._ai_busy or not self.ai_plan:
            return
        items = self.ai_plan.get("items") or []
        if 0 <= index < len(items):
            items.pop(index)
            if not items:
                self.ai_plan = None
            self._ai_render_plan()
            self._set_status("Мод убран из плана")

    def _ai_clear(self) -> None:
        if self._ai_busy:
            return
        self.ai_plan = None
        self._ai_render_plan()
        self._set_status("План очищен")

    def _ai_unique_name(self, base: str) -> str:
        base = (base or "ИИ-сборка").strip()[:40] or "ИИ-сборка"
        existing = {str(item.get("name") or "").casefold()
                    for item in (self.cfg.get("instances") or [])}
        if base.casefold() not in existing:
            return base
        for number in range(2, 100):
            suffix = " (%d)" % number
            candidate = base[:40 - len(suffix)].rstrip() + suffix
            if candidate.casefold() not in existing:
                return candidate
        return "ИИ-сборка"

    def _ai_build(self) -> None:
        if self._ai_busy or self.busy or not self.ai_plan:
            return
        items = self.ai_plan.get("items") or []
        if not items:
            return
        plan_entries = ai_builder.merge_install(items)
        if not plan_entries:
            messagebox.showwarning("ИИ", "В плане нет файлов для установки.")
            return
        name = self._ai_unique_name(self.ai_plan.get("title") or "ИИ-сборка")
        if not messagebox.askyesno(
                "Собрать сборку",
                "Создать сборку «%s»?\n\nMinecraft %s · %s\nФайлов к "
                "установке: %d\n\nМоды будут скачаны с Modrinth."
                % (name, self.ai_plan.get("version") or "",
                   self._ai_loader_key().capitalize(),
                   len(plan_entries))):
            return
        try:
            instance = instances.create(
                self.cfg, self._game_root(), name,
                self.ai_plan.get("version") or "", self._ai_loader_key(),
                self.loader_version
                if self._ai_loader_key() == self.loader else "")
        except (ValueError, OSError) as exc:
            messagebox.showerror("ИИ-сборка",
                                 "Не удалось создать сборку:\n%s" % exc)
            return
        self.ver_var.set(str(instance.get("version") or ""))
        self._apply_instance_state(instance)
        self._save_config()
        mods_dir = instances.instance_dir(self._game_root(), instance) / "mods"
        self._ai_busy = True
        self._ai_set_busy(True)
        try:
            self.ai_build_btn.set_text("Собираю…")
        except (AttributeError, tk.TclError):
            pass
        self._set_status("Собираю «%s»: %d файлов…"
                         % (instance.get("name") or "", len(plan_entries)))

        def work():
            try:
                installed = modrinth.install_plan(
                    plan_entries, mods_dir,
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("ai_built", (instance, len(installed),
                                         len(plan_entries))))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("ai_built_error", (instance, str(exc))))

        threading.Thread(target=work, daemon=True).start()

    def _on_ai_built(self, instance: dict, installed: int,
                     total: int) -> None:
        self._ai_busy = False
        self._ai_set_busy(False)
        try:
            self.ai_build_btn.set_text("Собрать сборку")
        except (AttributeError, tk.TclError):
            pass
        self._log("Сборка «%s»: установлено файлов %d из %d"
                  % (instance.get("name") or "", installed, total))
        self._set_status("Сборка «%s» готова ✔"
                         % (instance.get("name") or ""), ui.SUCCESS)
        self.ai_plan = None
        self._ai_render_plan()
        self.ver_var.set(str(instance.get("version") or ""))
        self._apply_instance_state(instance)
        self._save_config()
        self._reset_mods_cache()
        self._reload_versions()
        self._update_chip()
        self._update_info()
        self._render_instances()
        self._show("instances")

    def _on_ai_built_error(self, instance: dict, text: str) -> None:
        self._ai_busy = False
        self._ai_set_busy(False)
        try:
            self.ai_build_btn.set_text("Собрать сборку")
        except (AttributeError, tk.TclError):
            pass
        self._set_status("Ошибка установки модов", ui.DANGER)
        self._log("ИИ-сборка «%s»: %s"
                  % (instance.get("name") or "", text))
        messagebox.showerror(
            "ИИ-сборка",
            "Сборка «%s» создана, но часть модов не установилась:\n\n%s"
            % (instance.get("name") or "", text))

    def _build_settings(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(0, weight=1)

        canvas = tk.Canvas(page, bg=ui.BG, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(page, orient="vertical",
                               command=canvas.yview,
                               style="Vertical.TScrollbar")
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)

        inner = tk.Frame(canvas, bg=ui.BG)
        inner.columnconfigure(0, weight=1)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")

        def sync_scroll(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def on_canvas(event):
            canvas.itemconfigure(window, width=event.width)
            if inner.winfo_reqheight() > event.height:
                scroll.grid()
            else:
                scroll.grid_remove()

        def on_wheel(event):
            if inner.winfo_reqheight() > canvas.winfo_height():
                canvas.yview_scroll(int(-event.delta / 120), "units")

        def bind_wheel(widget):
            if not isinstance(widget, ttk.Combobox):
                widget.bind("<MouseWheel>", on_wheel, add="+")
            for child in widget.winfo_children():
                bind_wheel(child)

        inner.bind("<Configure>", sync_scroll)
        canvas.bind("<Configure>", on_canvas)
        canvas.bind("<MouseWheel>", on_wheel, add="+")

        self._page_header(inner, "Настройки",
                          "Аккаунт, память, Java и тема — сохраняется автоматически")

        # --- аккаунт --------------------------------------------------------
        account_card = ui.Card(inner, height=86, bg=ui.BG)
        account_card.grid(row=1, column=0, sticky="ew", padx=26,
                          pady=(0, 14))
        body = account_card.body
        body.columnconfigure(1, weight=1)
        self.acc_avatar = ui.Avatar(body, letter="P", size=44, bg=ui.CARD)
        self.acc_avatar.grid(row=0, column=0, rowspan=2, sticky="w")
        self.acc_name = tk.Label(body, text="Оффлайн-аккаунт", bg=ui.CARD,
                                 fg=ui.FG, font=ui.font(11, "bold"))
        self.acc_name.grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.acc_sub = tk.Label(
            body, text="Войдите в Ely.by — скины и серверы с Ely.by",
            bg=ui.CARD, fg=ui.MUTED, font=ui.font(8), wraplength=380,
            justify="left")
        self.acc_sub.grid(row=1, column=1, sticky="w", padx=(12, 0),
                          pady=(2, 0))
        self.acc_btn = ui.RoundedButton(body, text="Войти", height=40,
                                        width=118,
                                        command=self._open_login, bg=ui.CARD)
        self.acc_btn.grid(row=0, column=2, rowspan=2, sticky="e")
        for widget in (self.acc_avatar, self.acc_name, self.acc_sub):
            widget.bind("<Button-1>", lambda _e: self._account_card_click())

        card = ui.Card(inner, height=400, padding=16, bg=ui.BG)
        card.grid(row=2, column=0, sticky="ew", padx=26, pady=(0, 8))
        body = card.body
        body.columnconfigure(0, weight=1)

        def label(text, row, top=12):
            tk.Label(body, text=text, bg=ui.CARD, fg=ui.FG,
                     font=ui.font(10, "bold")).grid(
                row=row, column=0, sticky="w", pady=(0 if row == 0 else top, 6))

        # ник
        label("Никнейм (оффлайн)", 0, 0)
        self.nick_entry = ttk.Entry(body, textvariable=self.nick_var)
        self.nick_entry.grid(row=1, column=0, sticky="ew")

        # память
        label("Память (Xmx)", 2)
        mem_row = tk.Frame(body, bg=ui.CARD)
        mem_row.grid(row=3, column=0, sticky="ew")
        mem_row.columnconfigure(0, weight=1)
        self.mem_slider = ui.Slider(mem_row, from_=1024, to=16384, step=128,
                                    variable=self.mem_value,
                                    command=self._on_mem_change, bg=ui.CARD)
        self.mem_slider.grid(row=0, column=0, sticky="ew")
        self.mem_label = tk.Label(mem_row, text="2048 МБ", bg=ui.CARD,
                                  fg=ui.MUTED, font=ui.font(9), width=9)
        self.mem_label.grid(row=0, column=1, sticky="e", padx=(12, 0))

        # java
        label("Java", 4)
        java_row = tk.Frame(body, bg=ui.CARD)
        java_row.grid(row=5, column=0, sticky="ew")
        java_row.columnconfigure(0, weight=1)
        self.java_combo = ttk.Combobox(java_row, textvariable=self.java_var,
                                       state="readonly", values=[])
        self.java_combo.grid(row=0, column=0, sticky="ew", ipady=2)
        ttk.Button(java_row, text="…", width=3,
                   command=self._browse_java).grid(row=0, column=1, padx=(8, 0))
        self.java_download_btn = ttk.Button(
            java_row, text="Скачать Java", command=self._download_java)
        self.java_download_btn.grid(row=0, column=2, padx=(8, 0))

        # папка сборки
        label("Папка сборки", 6)
        dir_row = tk.Frame(body, bg=ui.CARD)
        dir_row.grid(row=7, column=0, sticky="ew")
        dir_row.columnconfigure(0, weight=1)
        ttk.Entry(dir_row, textvariable=self.dir_var,
                  state="readonly").grid(row=0, column=0, sticky="ew")
        ttk.Button(dir_row, text="Открыть",
                   command=self._open_game_dir).grid(row=0, column=1,
                                                     padx=(8, 0))

        # тема оформления
        label("Тема оформления", 8, 8)
        themes_row = tk.Frame(body, bg=ui.CARD)
        themes_row.grid(row=9, column=0, sticky="w")
        for index, (key, palette) in enumerate(ui.THEMES.items()):
            tile = ui.ThemeTile(themes_row, palette=palette,
                                label=palette["label"],
                                active=(key == self.theme),
                                command=lambda k=key: self._apply_theme(k),
                                bg=ui.CARD)
            tile.grid(row=0, column=index, padx=(0, 12))

        # обновления лаунчера
        label("Обновления лаунчера", 10, 10)
        upd_row = tk.Frame(body, bg=ui.CARD)
        upd_row.grid(row=11, column=0, sticky="ew")
        upd_row.columnconfigure(0, weight=1)
        self.update_status_label = tk.Label(
            upd_row, text="Версия %s" % APP_VERSION, bg=ui.CARD,
            fg=ui.MUTED, font=ui.font(9), anchor="w")
        self.update_status_label.grid(row=0, column=0, sticky="w")
        self.update_install_btn = ttk.Button(
            upd_row, text="Установить обновление",
            command=self._install_launcher_update, state="disabled")
        self.update_install_btn.grid(row=0, column=1, padx=(8, 8))
        self.update_install_btn.grid_remove()
        self.update_check_btn = ttk.Button(
            upd_row, text="Проверить обновления",
            command=lambda: self._check_launcher_update(silent=False))
        self.update_check_btn.grid(row=0, column=2)

        card.fit_height()
        bind_wheel(inner)
        sync_scroll()
        return page

    def _show(self, name: str) -> None:
        self.current_screen = name
        labels = {"home": "Играть", "account": "Аккаунт",
                  "instances": "Сборки", "ai": "ИИ-сборка",
                  "mods": "Моды", "shaders": "Шейдеры",
                  "tools": "Инструменты", "log": "Лог", "settings": "Настройки"}
        try:
            self.topbar_sub.configure(text=labels.get(name, name))
        except tk.TclError:
            pass
        for key, frame in self.screens.items():
            if key == name:
                frame.grid()
            else:
                frame.grid_remove()
        for key, button in self.nav.items():
            button.set_active(key == name)
        for key, button in self.nav_compact.items():
            button.set_active(key == name)
        if name == "mods":
            self._on_mods_open()
        elif name == "account":
            self._on_account_open()
        elif name == "ai":
            self._on_ai_open()
        elif name == "shaders":
            self._on_shaders_open()
        elif name == "tools":
            self._on_tools_open()
        elif name == "instances":
            self._render_instances()
        elif name == "home":
            self._refresh_home_cards()
        elif name == "log":
            try:
                self.log_text.see("end")
            except tk.TclError:
                pass

    def _cycle_theme(self) -> None:
        keys = list(ui.THEMES)
        index = keys.index(self.theme) if self.theme in keys else -1
        self._apply_theme(keys[(index + 1) % len(keys)])

    def _apply_theme(self, name: str) -> None:
        name = ui.set_theme(name)
        if name == self.theme:
            ui.dark_titlebar(self)
            return
        self.theme = name
        self.cfg["theme"] = name
        self._rebuild_ui()
        self._save_config()
        self._log("Тема оформления: %s" % ui.THEMES[name]["label"])

    def _rebuild_ui(self) -> None:
        """Пересобирает окно под новую палитру, сохраняя состояние."""
        screen = self.current_screen
        versions = list(self.ver_combo.cget("values") or ())
        java_values = list(self.java_combo.cget("values") or ())
        java_label = self.java_var.get()
        info = self.info_var.get()
        log_text = self.log_text.get("1.0", "end-1c")
        status = self.status_var.get()
        status_color = self.status_color
        percent = self.percent_var.get()
        progress = self.progress._value
        memory = self.mem_value.get()

        self.sidebar.destroy()
        self.content.destroy()
        self.configure(bg=ui.BG)
        ui.dark_titlebar(self)
        self._setup_style()
        self._build()

        self.ver_combo.configure(values=versions)
        self.java_combo.configure(values=java_values)
        self.java_var.set(java_label)
        self.info_var.set(info)
        self.mem_label.configure(text="%d МБ" % int(float(memory)))
        self.progress.set(progress)
        self.percent_var.set(percent)
        self._set_status(status, status_color)
        if self.busy:
            self.play_btn.set_enabled(False)
            self.play_btn.set_text("Запуск…")
        if log_text:
            self.log_text.configure(state="normal")
            self.log_text.insert("1.0", log_text)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self._update_account_ui()
        self._refresh_home_instance()
        self._show(screen)

    # -------------------------------------------------------------- config --
    def _load_config(self) -> dict:
        cfg = dict(CONFIG_DEFAULTS)
        try:
            if CONFIG_PATH.is_file():
                cfg.update(json.loads(CONFIG_PATH.read_text("utf-8")))
        except (OSError, ValueError):
            pass
        # Прежняя фиолетовая тема была темой по умолчанию — после редизайна
        # заменяем её новой зелёной, чтобы интерфейс сразу выглядел единообразно.
        if cfg.get("theme") == "purple" or cfg.get("theme") not in ui.THEMES:
            cfg["theme"] = ui.DEFAULT_THEME
        return cfg

    def _save_config(self) -> None:
        instance = self._active_instance()
        if instance:
            instance["version"] = self.ver_var.get()
            instance["loader"] = self.loader
            instance["loader_version"] = self.loader_version
            instance["fabric"] = self.loader == "fabric"
            instance["fabric_loader"] = (self.loader_version
                                         if self.loader == "fabric" else "")
        cfg = {
            "username": self.nick_var.get().strip() or "Player",
            "version": self.ver_var.get(),
            "memory_mb": self._memory(),
            "java_path": self._selected_java(),
            "show_snapshots": bool(self.snap_var.get()),
            "loader": self.loader,
            "loader_version": self.loader_version,
            "fabric": self.loader == "fabric",
            "fabric_loader": (self.loader_version
                              if self.loader == "fabric" else ""),
            "game_dir": self.cfg.get("game_dir", str(DEFAULT_GAME_DIR)),
            "ely_account": (self.account.to_config()
                            if self.account and not self.account.is_microsoft
                            else {}),
            "microsoft_account": (self.account.to_config()
                                  if self.account and self.account.is_microsoft
                                  else {}),
            "microsoft_client_id": self.cfg.get("microsoft_client_id") or "",
            "theme": self.theme,
            "curseforge_api_key": self.cfg.get("curseforge_api_key") or "",
            "ai_provider": ai_builder.provider_key(self.ai_provider_var.get()),
            "ai_base_url": self.ai_base_var.get().strip(),
            "ai_model": self.ai_model_var.get().strip(),
            "ai_api_key": ai_builder.protect_key(self.ai_key_var.get()),
            "update_url": self.cfg.get("update_url") or "",
            "check_updates": bool(self.cfg.get("check_updates", True)),
            "instances": self.cfg.get("instances") or [],
            "active_instance": self.cfg.get("active_instance") or "",
        }
        self.cfg = cfg
        try:
            CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                   "utf-8")
        except OSError as exc:
            self._log("Не удалось сохранить config.json: %s" % exc)

    def _persist_account(self) -> None:
        """Сохраняет только аккаунт, не трогая ещё не загруженные поля UI."""
        is_ms = bool(self.account and self.account.is_microsoft)
        self.cfg["ely_account"] = (self.account.to_config()
                                   if self.account and not is_ms else {})
        self.cfg["microsoft_account"] = (self.account.to_config()
                                         if is_ms else {})
        try:
            CONFIG_PATH.write_text(
                json.dumps(self.cfg, ensure_ascii=False, indent=2), "utf-8")
        except OSError as exc:
            self._log("Не удалось сохранить config.json: %s" % exc)

    @staticmethod
    def _provider_name(account=None) -> str:
        return "Microsoft" if (account is not None
                               and getattr(account, "is_microsoft", False)) \
            else "Ely.by"

    def _apply_config(self) -> None:
        self.nick_var.set(self.cfg.get("username") or "Player")
        memory = int(self.cfg.get("memory_mb") or 2048)
        self.mem_value.set(memory)
        self.mem_label.configure(text="%d МБ" % memory)
        self.snap_var.set(bool(self.cfg.get("show_snapshots")))
        instance = self._active_instance()
        self.ver_var.set(str(instance.get("version") or ""))
        self._apply_instance_state(instance)
        self.dir_var.set(str(self._instance_dir()))
        self.account = None
        for key in ("ely_account", "microsoft_account"):
            stored = self.cfg.get(key) or {}
            if not stored:
                continue
            try:
                self.account = auth.Account.from_config(stored)
                break
            except (ValueError, OSError, TypeError):
                self.account = None
        self._update_account_ui()
        self._refresh_home_instance()

    def _memory(self) -> int:
        try:
            value = int(self.mem_value.get())
        except (ValueError, tk.TclError):
            value = 2048
        return max(1024, min(value, 32768))

    def _on_mem_change(self, value) -> None:
        try:
            self.mem_label.configure(text="%d МБ" % int(float(value)))
        except (ValueError, tk.TclError):
            pass

    def _selected_java(self) -> str:
        return self.java_choices.get(self.java_var.get(),
                                     self.cfg.get("java_path", "") or "")

    def _instance_memory(self, instance: dict | None = None) -> int:
        instance = instance if instance is not None else self._active_instance()
        try:
            value = int((instance or {}).get("memory_mb") or 0)
        except (TypeError, ValueError):
            value = 0
        if value >= 512:
            return max(1024, min(value, 32768))
        return self._memory()

    def _instance_java(self, instance: dict | None = None) -> str:
        instance = instance if instance is not None else self._active_instance()
        path = str((instance or {}).get("java_path") or "")
        if path and os.path.isfile(path):
            return path
        return self._selected_java()

    def _instance_jvm_args(self, instance: dict | None = None) -> list:
        instance = instance if instance is not None else self._active_instance()
        raw = (instance or {}).get("jvm_args") or ""
        if isinstance(raw, (list, tuple)):
            return [str(item) for item in raw if str(item).strip()]
        text = str(raw).strip()
        if not text:
            return []
        try:
            return shlex.split(text, posix=True)
        except ValueError:
            return text.split()

    def _loader_label(self, loader=None, version=None) -> str:
        key = instances.normalize_loader(loader or self.loader)
        if key == "vanilla":
            return "Vanilla"
        name = core.LOADER_NAMES.get(key, key.title())
        return "%s %s" % (name, version or "авто")

    def _instance_loader_label(self, instance: dict) -> str:
        loader = instances.loader_of(instance)
        if loader == "vanilla":
            return "Vanilla"
        return self._loader_label(loader,
                                  instances.loader_version_of(instance))

    def _is_modded(self) -> bool:
        return self.loader in MODDED_LOADERS

    def _apply_instance_state(self, instance: dict) -> None:
        self.loader = instances.loader_of(instance)
        self.loader_version = instances.loader_version_of(instance)
        self.loader_var.set(core.LOADER_NAMES.get(self.loader, "Vanilla"))

    def _update_chip(self) -> None:
        nick = (self.account.name if self.account
                else (self.nick_var.get().strip() or "Player"))
        self.chip_nick.configure(text=nick)
        self.avatar.set_letter(nick)
        loader = self._loader_label()
        version = self.ver_var.get() or "версия не выбрана"
        if self.account:
            subtitle = "%s • вход выполнен" % self._provider_name(self.account)
        else:
            subtitle = "Оффлайн-аккаунт"
        self.chip_ver.configure(text=subtitle)
        instance = self._active_instance().get("name") or "Сборка"
        try:
            self.top_meta.configure(
                text="%s   •   %s   •   %s" % (instance, version, loader))
        except (tk.TclError, AttributeError):
            pass
        self._update_mods_chip()
        self._update_shader_chip()
        self._update_tools_chip()
        self._update_hero()
        self._refresh_home_cards()

    def _update_info(self) -> None:
        parts = [self._loader_label()]
        if self.required_java:
            parts.append("Java %d+" % self.required_java)
        self.info_var.set("   •   ".join(parts))

    # -------------------------------------------------------------- account --
    def _open_account_page(self) -> None:
        self._show("account")

    def _account_card_click(self) -> None:
        """Без аккаунта — вход в лаунчере, с аккаунтом — личный кабинет."""
        if self.account is None:
            self._open_login()
        else:
            self._open_account_page()

    def _update_account_ui(self) -> None:
        if self.account is not None:
            name = self.account.name
            provider = self._provider_name(self.account)
            self.acc_avatar.set_letter(name)
            self.acc_name.configure(text=name)
            self.acc_sub.configure(
                text="%s • вход выполнен • %s ↗"
                     % (provider, "аккаунт Microsoft" if self.account.is_microsoft
                        else "сайт Ely.by"),
                fg=ui.ACCENT)
            self.acc_btn.set_text("Выйти")
            self.acc_btn.set_command(self._logout)
            self.nick_var.set(name)
            self.nick_entry.configure(state="disabled")
        else:
            nick = self.nick_var.get().strip() or "Player"
            self.acc_avatar.set_letter(nick)
            self.acc_name.configure(text="Оффлайн-аккаунт")
            self.acc_sub.configure(
                text="Нажмите, чтобы войти: Ely.by или Microsoft",
                fg=ui.MUTED)
            self.acc_btn.set_text("Войти")
            self.acc_btn.set_command(self._open_login)
            self.nick_entry.configure(state="normal")
        for widget in (self.acc_avatar, self.acc_name, self.acc_sub):
            widget.configure(cursor="hand2")

        home_avatar = getattr(self, "home_acc_avatar", None)
        if home_avatar is not None:
            display = self.account.name if self.account else (
                self.nick_var.get().strip() or "Player")
            home_avatar.set_letter(display)
            self.home_acc_name.configure(text=display)
            if self.account is not None:
                self.home_acc_sub.configure(
                    text="%s • вход выполнен" % self._provider_name(self.account),
                    fg=ui.ACCENT)
                self.home_acc_btn.set_text("Управление аккаунтом")
                self.home_acc_btn.set_command(self._open_account_page)
                self.home_acc_logout.pack(pady=(8, 0))
            else:
                self.home_acc_sub.configure(text="Оффлайн-профиль",
                                            fg=ui.MUTED)
                self.home_acc_btn.set_text("Войти в аккаунт")
                self.home_acc_btn.set_command(self._open_login)
                self.home_acc_logout.pack_forget()
        self._update_chip()
        self._update_account_page()
        self._apply_skin_avatar()
        if getattr(self, "current_screen", "") == "account":
            self._on_account_open()

    def _open_login(self) -> None:
        if self.account is not None:
            return
        dialog = self.login_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.lift()
                    return
            except tk.TclError:
                pass
        self.login_dialog = ui.LoginDialog(self, self._submit_login,
                                           on_microsoft=self._open_microsoft_login)

    def _open_microsoft_login(self) -> None:
        if self.account is not None:
            return
        dialog = self.login_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.close()
            except tk.TclError:
                pass
        self.login_dialog = None
        initial = str(self.cfg.get("microsoft_client_id") or "")
        if not initial:
            stored = self.cfg.get("microsoft_account") or {}
            initial = str(stored.get("client_id") or "")
        self.login_dialog = ui.MicrosoftLoginDialog(
            self, self._start_microsoft_device, self._cancel_microsoft_login,
            initial_client_id=initial)

    def _cancel_microsoft_login(self) -> None:
        cancel = self._ms_cancel
        self._ms_cancel = None
        if cancel is not None:
            cancel.set()

    def _start_microsoft_device(self, client_id: str) -> None:
        client_id = (client_id or "").strip()
        if not client_id:
            return
        self.cfg["microsoft_client_id"] = client_id
        self._cancel_microsoft_login()
        cancel = threading.Event()
        self._ms_cancel = cancel
        try:
            self._persist_account()
        except OSError:
            pass

        def work() -> None:
            try:
                account = auth.microsoft_login(
                    client_id,
                    on_code=lambda info: self.q.put(("ms_code", info)),
                    cancel=cancel)
                self.q.put(("login_ok", account))
            except auth.AuthError as exc:
                self.q.put(("login_error", exc))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("login_error",
                            auth.AuthError("Непредвиденная ошибка: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _submit_login(self, username: str, password: str, totp: str) -> None:
        def work() -> None:
            try:
                account = auth.login(username, password, totp)
                self.q.put(("login_ok", account))
            except auth.AuthError as exc:
                self.q.put(("login_error", exc))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("login_error",
                            auth.AuthError("Непредвиденная ошибка: %s" % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _close_login(self) -> None:
        dialog = self.login_dialog
        self.login_dialog = None
        if dialog is not None:
            try:
                dialog.close()
            except tk.TclError:
                pass
        self.after(80, lambda: ui.dark_titlebar(self))

    def _logout(self) -> None:
        if self.account is None:
            return
        account = self.account
        provider = self._provider_name(account)
        self.account = None
        self._cancel_microsoft_login()
        self._persist_account()
        self._update_account_ui()
        self._log("Вы вышли из аккаунта %s (%s)" % (provider, account.name))
        self._set_status("Оффлайн-аккаунт")
        threading.Thread(target=auth.invalidate, args=(account,),
                         daemon=True).start()

    def _restore_account(self) -> None:
        account = self.account
        if account is None:
            return
        provider = self._provider_name(account)
        try:
            fresh = auth.restore(account)
        except auth.AuthError as exc:
            if exc.network:
                self.q.put(("status",
                            "Нет связи с %s — использую сохранённую сессию"
                            % provider))
            else:
                self.q.put(("account_lost", "%s: %s" % (provider, exc.message)))
            return
        self.q.put(("account", fresh))

    # --------------------------------------------------------- account tab --
    def _skin_identity(self) -> tuple:
        """(ник, uuid, провайдер) текущего аккаунта или оффлайн-профиля."""
        if self.account is not None:
            return (str(self.account.name or ""),
                    str(getattr(self.account, "uuid", "") or ""),
                    "microsoft" if self.account.is_microsoft else "ely")
        return (self.nick_var.get().strip() or "Player", "", "ely")

    def _skin_identity_key(self) -> tuple:
        nickname, uuid, provider = self._skin_identity()
        return (nickname.lower(), uuid.lower(), provider)

    def _saves_dir(self) -> Path:
        return self._instance_dir() / "saves"

    def _build_account(self) -> tk.Frame:
        page = tk.Frame(self.screen_host, bg=ui.BG)
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)

        header = self._page_header(
            page, "Аккаунт",
            "Скин Ely.by, 3D-превью и миры активной сборки")
        chip = tk.Frame(header, bg=ui.CARD, padx=12, pady=8)
        chip.grid(row=0, column=1, sticky="e")
        self.acc_page_chip = tk.Label(chip, text="", bg=ui.CARD, fg=ui.MUTED,
                                      font=ui.font(9))
        self.acc_page_chip.pack(anchor="e")

        holder, inner, canvas = self._make_scroll(page)
        holder.grid(row=1, column=0, sticky="nsew")
        inner.columnconfigure(0, weight=1)
        self._account_canvas = canvas

        top = tk.Frame(inner, bg=ui.BG)
        top.grid(row=0, column=0, sticky="ew", padx=26, pady=(0, 12))
        top.columnconfigure(0, weight=1, uniform="acc")
        top.columnconfigure(1, weight=1, uniform="acc")
        top.rowconfigure(0, weight=1)

        # --- карточка профиля ------------------------------------------------
        profile = ui.Card(top, height=340, width=200, padding=18, bg=ui.BG)
        profile.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.acc_profile_card = profile
        body = profile.body
        tk.Label(body, text="ELY.BY  •  ПРОФИЛЬ", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(7, "bold")).pack(anchor="w")
        who = tk.Frame(body, bg=ui.CARD)
        who.pack(fill="x", pady=(10, 0))
        self.acc_page_avatar = ui.Avatar(who, letter="P", size=64,
                                         bg=ui.CARD)
        self.acc_page_avatar.pack(side="left")
        names = tk.Frame(who, bg=ui.CARD)
        names.pack(side="left", fill="x", expand=True, padx=(12, 0))
        self.acc_page_name = tk.Label(names, text="Игрок", bg=ui.CARD,
                                      fg=ui.FG, font=ui.font(13, "bold"),
                                      anchor="w")
        self.acc_page_name.pack(anchor="w")
        self.acc_page_sub = tk.Label(names, text="", bg=ui.CARD, fg=ui.MUTED,
                                     font=ui.font(8), anchor="w",
                                     justify="left", wraplength=170)
        self.acc_page_sub.pack(anchor="w", pady=(2, 0))
        self.acc_page_uuid = tk.Label(body, text="", bg=ui.CARD, fg=ui.SUBTLE,
                                      font=ui.font(8), anchor="w")
        self.acc_page_uuid.pack(anchor="w", pady=(8, 0))

        self.acc_page_skin_btn = ui.RoundedButton(
            body, text="Сменить скин на Ely.by", height=40, width=200,
            fill=ui.ACCENT, hover=ui.ACCENT_HOVER, fg=ui.ON_ACCENT,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._open_skin_dialog)
        self.acc_page_skin_btn.pack(fill="x", pady=(14, 0))
        self.acc_page_login_btn = ui.RoundedButton(
            body, text="Войти в Ely.by", height=36, width=200,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            bg=ui.CARD, font_=ui.font(9, "bold"),
            command=self._open_login)
        self.acc_page_login_btn.pack(fill="x", pady=(8, 0))
        links = tk.Frame(body, bg=ui.CARD)
        links.pack(fill="x", pady=(8, 0))
        links.columnconfigure(0, weight=1, uniform="acclink")
        links.columnconfigure(1, weight=1, uniform="acclink")
        self.acc_page_site_btn = ui.RoundedButton(
            links, text="Открыть Ely.by", height=34, width=120,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            bg=ui.CARD, font_=ui.font(8, "bold"),
            command=lambda: webbrowser.open(ely_skin.SITE))
        self.acc_page_site_btn.grid(row=0, column=0, sticky="ew")
        self.acc_page_refresh_btn = ui.RoundedButton(
            links, text="Обновить скин", height=34, width=120,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            bg=ui.CARD, font_=ui.font(8, "bold"),
            command=self._refresh_account_skin)
        self.acc_page_refresh_btn.grid(row=0, column=1, sticky="ew",
                                       padx=(6, 0))
        self.acc_page_hint = tk.Label(
            body, text="", bg=ui.CARD, fg=ui.MUTED, font=ui.font(8),
            anchor="w", justify="left", wraplength=260)
        self.acc_page_hint.pack(fill="x", pady=(10, 0))

        # --- 3D-превью скина -------------------------------------------------
        preview = ui.Card(top, height=340, width=200, padding=18, bg=ui.BG)
        preview.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.acc_preview_card = preview
        body = preview.body
        head = tk.Frame(body, bg=ui.CARD)
        head.pack(fill="x")
        tk.Label(head, text="СКИН  •  3D-ПРЕВЬЮ", bg=ui.CARD, fg=ui.MUTED,
                 font=ui.font(7, "bold")).pack(side="left")
        self.acc_page_model = tk.Label(head, text="", bg=ui.CARD,
                                       fg=ui.ACCENT, font=ui.font(8, "bold"))
        self.acc_page_model.pack(side="right")
        self.acc_skin_canvas = tk.Canvas(
            body, bg=ui.CARD_SOFT, highlightthickness=0, bd=0,
            height=248, cursor="fleur")
        self.acc_skin_canvas.pack(fill="both", expand=True, pady=(10, 6))
        self.acc_skin_canvas.bind("<ButtonPress-1>", self._on_skin_press)
        self.acc_skin_canvas.bind("<B1-Motion>", self._on_skin_drag)
        self.acc_skin_canvas.bind("<ButtonRelease-1>", self._on_skin_release)
        self.acc_skin_canvas.bind("<MouseWheel>", self._on_skin_wheel)
        self.acc_skin_canvas.bind(
            "<Configure>", lambda _e: self._schedule_account_skin_render())
        tk.Label(body, text="Потяните мышью — поворот  •  колесо — масштаб",
                 bg=ui.CARD, fg=ui.SUBTLE, font=ui.font(8),
                 anchor="center").pack(fill="x")

        # обе карточки одной высоты — по более высокой из них
        self._fit_account_cards()

        # --- миры сборки -----------------------------------------------------
        worlds_card = ui.Card(inner, height=150, width=200, padding=18,
                              bg=ui.BG)
        worlds_card.grid(row=1, column=0, sticky="ew", padx=26, pady=(0, 18))
        self.acc_worlds_card = worlds_card
        body = worlds_card.body
        body.columnconfigure(0, weight=1)
        head = tk.Frame(body, bg=ui.CARD)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        self.acc_worlds_title = tk.Label(head, text="МИРЫ", bg=ui.CARD,
                                         fg=ui.FG, font=ui.font(10, "bold"),
                                         anchor="w")
        self.acc_worlds_title.grid(row=0, column=0, sticky="w")
        self.acc_worlds_sub = tk.Label(head, text="", bg=ui.CARD, fg=ui.MUTED,
                                       font=ui.font(8), anchor="w",
                                       justify="left", wraplength=360)
        self.acc_worlds_sub.grid(row=1, column=0, sticky="w", pady=(2, 0))
        buttons = tk.Frame(head, bg=ui.CARD)
        buttons.grid(row=0, column=1, rowspan=2, sticky="e")
        self.acc_worlds_refresh = ui.RoundedButton(
            buttons, text="Обновить", height=34, width=104,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG, bg=ui.CARD,
            font_=ui.font(8, "bold"), command=self._reload_account_worlds)
        self.acc_worlds_refresh.pack(side="left", padx=(0, 6))
        self.acc_worlds_folder = ui.RoundedButton(
            buttons, text="Открыть папку", height=34, width=132,
            fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG, bg=ui.CARD,
            font_=ui.font(8, "bold"), command=self._open_saves_folder)
        self.acc_worlds_folder.pack(side="left")
        self.acc_worlds_list = tk.Frame(body, bg=ui.CARD)
        self.acc_worlds_list.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.acc_worlds_list.columnconfigure(0, weight=1)
        self._render_account_worlds()
        return page

    # --- вкладка «Аккаунт»: обновление интерфейса --------------------------
    def _on_account_open(self) -> None:
        self._update_account_page()
        self._apply_skin_avatar()
        self._ensure_account_skin()
        if self.current_screen == "account":
            self._render_account_skin()
        self._reload_account_worlds()

    def _update_account_page(self) -> None:
        if getattr(self, "acc_page_name", None) is None:
            return
        try:
            if not self.acc_page_name.winfo_exists():
                return
        except tk.TclError:
            return
        account = self.account
        nickname, _uuid, _provider = self._skin_identity()
        try:
            if account is not None:
                self.acc_page_name.configure(text=account.name)
                provider = self._provider_name(account)
                self.acc_page_sub.configure(
                    text="%s  •  вход выполнен" % provider, fg=ui.ACCENT)
                self.acc_page_uuid.configure(
                    text=("UUID: " + ely_skin.short_uuid(account.uuid))
                    if account.uuid else "")
                self.acc_page_login_btn.set_text("Выйти из аккаунта")
                self.acc_page_login_btn.set_command(self._logout)
                if account.is_microsoft:
                    self.acc_page_hint.configure(
                        text="Аккаунт Microsoft: скин и плащ выдаёт Mojang. "
                             "Сменить скин через Ely.by можно, указав логин "
                             "и пароль Ely.by в диалоге.")
                    self.acc_page_site_btn.set_text("Открыть Microsoft")
                    self.acc_page_site_btn.set_command(
                        lambda: webbrowser.open(
                            "https://account.microsoft.com/"))
                else:
                    self.acc_page_hint.configure(
                        text="Скин берётся с Ely.by по нику. Для смены "
                             "укажите логин и пароль Ely.by в диалоге — "
                             "пароль не сохраняется.")
                    self.acc_page_site_btn.set_text("Открыть Ely.by")
                    self.acc_page_site_btn.set_command(
                        lambda: webbrowser.open(ely_skin.SITE))
            else:
                self.acc_page_name.configure(text=nickname)
                self.acc_page_sub.configure(
                    text="Оффлайн-профиль  •  скин берётся с Ely.by по нику",
                    fg=ui.MUTED)
                self.acc_page_uuid.configure(text="")
                self.acc_page_login_btn.set_text("Войти в Ely.by")
                self.acc_page_login_btn.set_command(self._open_login)
                self.acc_page_hint.configure(
                    text="Вход нужен для управления аккаунтом Ely.by. Скин "
                         "по нику показывается и без входа.")
                self.acc_page_site_btn.set_text("Открыть Ely.by")
                self.acc_page_site_btn.set_command(
                    lambda: webbrowser.open(ely_skin.SITE))
        except tk.TclError:
            return
        self._update_account_skin_labels()
        self._fit_account_cards()

    def _fit_account_cards(self) -> None:
        """Выравнивает высоту карточек профиля и 3D-превью под содержимое."""
        cards = [card for card in
                 (getattr(self, "acc_profile_card", None),
                  getattr(self, "acc_preview_card", None))
                 if card is not None]
        if not cards:
            return
        try:
            for card in cards:
                card.fit_height()
            shared = max(card.winfo_reqheight() for card in cards)
            for card in cards:
                card.configure(height=shared)
        except tk.TclError:
            pass

    def _update_account_skin_labels(self) -> None:
        label = getattr(self, "acc_page_model", None)
        if label is None:
            return
        try:
            if self._skin_image is not None \
                    and self._skin_image_key == self._skin_identity_key():
                text = ("Тонкая модель (slim)" if self._skin_slim
                        else "Классическая модель")
                if (self._skin_tex or {}).get("cape_url"):
                    text += "  •  плащ"
            else:
                text = ""
            label.configure(text=text)
            nickname, _uuid, provider = self._skin_identity()
            prov = "Microsoft" if provider == "microsoft" else "Ely.by"
            self.acc_page_chip.configure(
                text="%s  •  скин %s" % (nickname, prov))
        except tk.TclError:
            pass

    # --- вкладка «Аккаунт»: загрузка текстур скина -------------------------
    def _ensure_account_skin(self, force: bool = False) -> None:
        if not hasattr(self, "q"):
            return
        nickname, uuid, provider = self._skin_identity()
        key = self._skin_identity_key()
        if not force and key == self._skin_tex_key:
            return
        self._skin_tex_key = key
        self._skin_seq += 1
        seq = self._skin_seq
        self._skin_busy = True
        if self._skin_image_key != key:
            # Другая личность — прежний скин не показываем
            self._skin_image = None
            self._skin_image_key = None
            self._skin_error = ""
            self._skin_slim = False
            self._skin_tex = {}
            self._reset_skin_avatars()
        self._update_account_skin_labels()
        if not force:
            self._set_status("Загружаю скин с Ely.by…")
            self._log("Скин: загружаю текстуру для %s (%s)"
                      % (nickname, "Microsoft" if provider == "microsoft"
                         else "Ely.by"))
        if self.current_screen == "account":
            self._render_account_skin()

        def work() -> None:
            try:
                tex = ely_skin.fetch_textures(
                    nickname=nickname, uuid=uuid, provider=provider,
                    cache_bust=force, timeout=15)
            except ely_skin.SkinError as exc:
                self.q.put(("skin_loaded", (seq, key, {}, None, exc.message)))
                return
            except Exception as exc:  # noqa: BLE001
                self.q.put(("skin_loaded",
                            (seq, key, {}, None, "ошибка: %s" % exc)))
                return
            tex = tex if isinstance(tex, dict) else {}
            url = str(tex.get("skin_url") or "")
            image = None
            error = ""
            if url:
                try:
                    image = ely_skin.download_skin(url, timeout=15)
                except ely_skin.SkinError as exc:
                    error = exc.message
                except Exception as exc:  # noqa: BLE001
                    error = "ошибка загрузки: %s" % exc
            else:
                error = "скин не найден на Ely.by"
            self.q.put(("skin_loaded", (seq, key, tex, image, error)))

        threading.Thread(target=work, daemon=True).start()

    def _refresh_account_skin(self) -> None:
        self._skin_tex_key = None
        self._set_status("Обновляю скин с Ely.by…")
        self._ensure_account_skin(force=True)
        self._reload_account_worlds()

    def _on_skin_loaded(self, seq, key, tex, image, error) -> None:
        if seq != self._skin_seq:
            return
        self._skin_busy = False
        if key != self._skin_identity_key():
            return
        tex = tex if isinstance(tex, dict) else {}
        if tex:
            self._skin_tex = tex
            self._skin_slim = (str(tex.get("model") or "").lower() == "slim")
        if image is not None:
            self._skin_image = image
            self._skin_image_key = key
            self._skin_error = ""
            self._apply_skin_avatar()
            self._set_status("Скин загружен с Ely.by", ui.SUCCESS)
        else:
            if self._skin_image_key != key:
                self._skin_image = None
                self._skin_slim = False
            if self._skin_image is None:
                self._skin_error = error or "скин не найден"
                self._set_status("Скин не найден на Ely.by: %s"
                                 % self._skin_error, ui.MUTED)
            else:
                self._set_status("Не удалось обновить скин: %s"
                                 % (error or "нет связи"), ui.MUTED)
        self._update_account_skin_labels()
        if self.current_screen == "account":
            self._render_account_skin()

    def _render_account_skin(self) -> None:
        after_id = getattr(self, "_skin_render_after", None)
        self._skin_render_after = None
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        canvas = getattr(self, "acc_skin_canvas", None)
        if canvas is None:
            return
        try:
            if not canvas.winfo_exists():
                return
            width = int(canvas.winfo_width())
            height = int(canvas.winfo_height())
        except tk.TclError:
            return
        if width <= 16 or height <= 16:
            return  # ещё не разложено — перерисуем по <Configure>
        canvas.delete("all")
        image = self._skin_image
        if image is None:
            key = self._skin_identity_key()
            if self._skin_busy:
                text = "Загружаю скин с Ely.by…"
            elif self._skin_error and self._skin_tex_key == key:
                text = ("Скин недоступен\n%s\n\nПроверьте ник или нажмите "
                        "«Обновить скин»" % self._skin_error)
            else:
                text = ("Скин пока не загружен\nНажмите «Обновить скин»")
            canvas.create_text(width / 2, height / 2, text=text,
                               fill=ui.MUTED, font=ui.font(9),
                               justify="center", width=max(120, width - 36))
            return
        try:
            from PIL import ImageTk
            rendered = ely_skin.render_skin(
                image, slim=bool(self._skin_slim), yaw=self._skin_yaw,
                pitch=self._skin_pitch, width=width, height=height,
                zoom=self._skin_zoom,
                supersample=2 if self._skin_dragging else 3)
            self._skin_photo = ImageTk.PhotoImage(rendered)
        except Exception as exc:  # noqa: BLE001
            canvas.create_text(width / 2, height / 2,
                               text="Не удалось показать скин:\n%s" % exc,
                               fill=ui.DANGER, font=ui.font(9),
                               justify="center", width=max(120, width - 36))
            return
        canvas.create_image(width / 2, height / 2, image=self._skin_photo,
                            anchor="center")

    def _schedule_account_skin_render(self) -> None:
        after_id = getattr(self, "_skin_render_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        try:
            self._skin_render_after = self.after(25, self._render_account_skin)
        except tk.TclError:
            self._skin_render_after = None

    def _on_skin_press(self, event) -> None:
        self._skin_drag = (event.x, event.y, self._skin_yaw,
                           self._skin_pitch)
        self._skin_dragging = True

    def _on_skin_drag(self, event) -> None:
        drag = self._skin_drag
        if drag is None:
            return
        x0, y0, yaw0, pitch0 = drag
        self._skin_yaw = (yaw0 + (event.x - x0) * 0.8) % 360.0
        self._skin_pitch = max(-75.0, min(75.0,
                                          pitch0 + (event.y - y0) * 0.5))
        self._render_account_skin()

    def _on_skin_release(self, _event=None) -> None:
        self._skin_drag = None
        if self._skin_dragging:
            self._skin_dragging = False
            self._render_account_skin()

    def _on_skin_wheel(self, event) -> None:
        step = 0.08 if getattr(event, "delta", 0) > 0 else -0.08
        self._skin_zoom = max(0.65, min(1.8, self._skin_zoom + step))
        self._render_account_skin()

    # --- вкладка «Аккаунт»: аватар из скина --------------------------------
    def _reset_skin_avatars(self) -> None:
        for name in ("avatar", "home_acc_avatar", "acc_page_avatar",
                     "acc_avatar"):
            avatar = getattr(self, name, None)
            if avatar is not None:
                try:
                    avatar.clear_image()
                except tk.TclError:
                    pass

    def _apply_skin_avatar(self) -> None:
        image = self._skin_image
        if image is None or self._skin_image_key != self._skin_identity_key():
            return
        cache_key = self._skin_image_key
        for name in ("avatar", "home_acc_avatar", "acc_page_avatar",
                     "acc_avatar"):
            avatar = getattr(self, name, None)
            if avatar is None:
                continue
            size = int(getattr(avatar, "_size", 84) or 84)
            photo = self._skin_avatar_photos.get((cache_key, size))
            if photo is None:
                try:
                    from PIL import ImageTk
                    photo = ImageTk.PhotoImage(
                        ely_skin.face_avatar(image, size))
                except Exception:  # noqa: BLE001
                    continue
                self._skin_avatar_photos[(cache_key, size)] = photo
            try:
                avatar.set_image(photo)
            except tk.TclError:
                pass

    # --- вкладка «Аккаунт»: смена скина ------------------------------------
    def _open_skin_dialog(self) -> None:
        dialog = self._skin_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.lift()
                    dialog.focus_set()
                    return
            except tk.TclError:
                pass
        if self.account is not None and not self.account.is_microsoft:
            default_login = self.account.name
        else:
            default_login = self.nick_var.get().strip() or ""
        self._skin_dialog = SkinChangeDialog(
            self, default_login=default_login,
            submit=self._submit_skin_change)

    def _submit_skin_change(self, login: str, password: str, totp: str,
                            path: str, data: bytes) -> None:
        if self._skin_change_busy:
            return
        self._skin_change_busy = True
        dialog = self._skin_dialog
        if dialog is not None:
            try:
                dialog.set_busy(True)
            except tk.TclError:
                pass

        def work() -> None:
            def log(text: str) -> None:
                self.q.put(("skin_change_status", text))
            try:
                result = ely_skin.change_skin(
                    login, password, data, totp=totp, timeout=30, log=log)
                self.q.put(("skin_changed", (result, path)))
            except ely_skin.SkinError as exc:
                self.q.put(("skin_change_error", exc))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("skin_change_error",
                            ely_skin.SkinError("Непредвиденная ошибка: %s"
                                               % exc)))

        threading.Thread(target=work, daemon=True).start()

    def _on_skin_changed(self, result: dict, path: str) -> None:
        self._skin_change_busy = False
        dialog = self._skin_dialog
        self._skin_dialog = None
        if dialog is not None:
            try:
                dialog.close()
            except tk.TclError:
                pass
        nickname = ""
        if isinstance(result, dict):
            nickname = str(result.get("nickname") or "")
        skin_id = result.get("skin_id") if isinstance(result, dict) else ""
        self._log("Скин загружен на Ely.by и надет (ID %s)%s"
                  % (skin_id, (" — аккаунт " + nickname) if nickname else ""))
        self._set_status("Скин обновлён на Ely.by", ui.SUCCESS)
        self._skin_tex_key = None
        self._ensure_account_skin(force=True)
        messagebox.showinfo(
            "Ely.by",
            "Скин загружен и надет на аккаунт%s.\nОн появится в игре после "
            "перезапуска или смены мира."
            % ((" " + nickname) if nickname else ""), parent=self)

    def _on_skin_change_error(self, error) -> None:
        self._skin_change_busy = False
        dialog = self._skin_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.set_busy(False)
                    dialog.show_error(error.message,
                                      needs_2fa=bool(error.needs_2fa))
            except tk.TclError:
                pass
        self._set_status("Скин не изменён: %s" % error.message, ui.DANGER)
        self._log("Ely.by: не удалось сменить скин — %s" % error.message)

    # --- вкладка «Аккаунт»: миры -------------------------------------------
    def _open_folder(self, path: Path) -> None:
        try:
            path.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                webbrowser.open(path.as_uri())
        except OSError as exc:
            self._set_status("Не удалось открыть папку: %s" % exc, ui.DANGER)

    def _open_saves_folder(self) -> None:
        self._open_folder(self._saves_dir())

    def _open_world_folder(self, world: dict) -> None:
        folder = Path(str(world.get("path") or ""))
        if not folder.is_dir():
            folder = self._saves_dir() / str(world.get("folder") or "")
        if not folder.is_dir():
            self._set_status("Папка мира не найдена — обновите список",
                             ui.DANGER)
            return
        self._open_folder(folder)

    def _world_icon(self, world: dict, size: int):
        icon_path = str(world.get("icon") or "")
        if not icon_path:
            return None
        try:
            mtime = os.path.getmtime(icon_path)
        except OSError:
            return None
        cache_key = (icon_path, round(mtime, 1), size)
        if cache_key in self._world_icon_cache:
            return self._world_icon_cache[cache_key]
        try:
            from PIL import Image, ImageDraw, ImageTk
            image = Image.open(icon_path).convert("RGBA")
            side = size * 2
            image = image.resize((side, side), Image.LANCZOS)
            mask = Image.new("L", (side, side), 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, side - 1, side - 1), radius=max(4, side // 6),
                fill=255)
            rounded = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            rounded.paste(image, (0, 0), mask)
            photo = ImageTk.PhotoImage(
                rounded.resize((size, size), Image.LANCZOS))
        except Exception:  # noqa: BLE001
            photo = None
        self._world_icon_cache[cache_key] = photo
        return photo

    @staticmethod
    def _world_subtitle(world: dict) -> str:
        if world.get("error") and not world.get("version"):
            return "Повреждён или неполный: %s" % world.get("error")
        parts = []
        version = str(world.get("version") or "")
        if version:
            parts.append("Minecraft " + version)
        if world.get("hardcore"):
            parts.append("Хардкор")
        else:
            mode = worlds.game_mode_label(world.get("game_type"))
            if mode:
                parts.append(mode)
        if world.get("cheats"):
            parts.append("читы")
        mtime = float(world.get("mtime") or 0)
        if mtime > 0:
            parts.append(time.strftime("%d.%m.%Y %H:%M",
                                       time.localtime(mtime)))
        if not parts:
            parts.append("level.dat не прочитан")
        return "  •  ".join(parts)

    def _reload_account_worlds(self) -> None:
        if getattr(self, "acc_worlds_list", None) is None:
            return
        directory = self._instance_dir()
        instance = self._active_instance()
        key = (str(directory), str((instance or {}).get("id") or ""))
        self._worlds_seq += 1
        seq = self._worlds_seq
        self._worlds_key = key
        self._worlds_busy = True
        try:
            if self.acc_worlds_sub.winfo_exists():
                self.acc_worlds_sub.configure(text="Сканирую папку saves…")
        except tk.TclError:
            pass

        def work() -> None:
            try:
                items = worlds.list_saves(directory)
            except Exception as exc:  # noqa: BLE001
                self.q.put(("worlds_error", (seq, key, str(exc))))
                return
            self.q.put(("worlds", (seq, key, items)))

        threading.Thread(target=work, daemon=True).start()

    def _on_worlds_loaded(self, seq, key, items) -> None:
        if seq != self._worlds_seq:
            return
        self._worlds_busy = False
        self._worlds = list(items or [])
        self._worlds_key = key
        self._render_account_worlds()

    def _render_account_worlds(self) -> None:
        container = getattr(self, "acc_worlds_list", None)
        if container is None:
            return
        try:
            if not container.winfo_exists():
                return
        except tk.TclError:
            return
        for child in container.winfo_children():
            child.destroy()
        instance = self._active_instance()
        instance_name = str((instance or {}).get("name") or "сборка")
        directory = self._saves_dir()
        world_list = self._worlds
        try:
            self.acc_worlds_title.configure(
                text="МИРЫ  •  %s" % instance_name)
            if self._worlds_busy:
                subtitle = "Сканирую папку saves…"
            elif not directory.is_dir():
                subtitle = "Папка saves ещё не создана в этой сборке"
            elif not world_list:
                subtitle = "В папке saves пока нет миров"
            else:
                subtitle = ("Сохранений: %d  •  %s"
                            % (len(world_list), directory))
            self.acc_worlds_sub.configure(text=subtitle)
        except tk.TclError:
            pass
        if not world_list:
            empty = tk.Frame(container, bg=ui.CARD_SOFT, padx=14, pady=14)
            empty.grid(row=0, column=0, sticky="ew")
            if directory.is_dir():
                message = ("В папке saves нет миров. Запустите игру и "
                           "создайте мир — он появится в этом списке.")
            else:
                message = ("Сборка ещё не запускалась: папки saves нет. "
                           "Создайте мир в игре, и он появится здесь.")
            tk.Label(empty, text=message, bg=ui.CARD_SOFT, fg=ui.MUTED,
                     font=ui.font(9), anchor="w", justify="left",
                     wraplength=560).pack(fill="x")
        else:
            for index, world in enumerate(world_list):
                self._build_world_row(container, world, index)
        card = getattr(self, "acc_worlds_card", None)
        if card is not None:
            try:
                card.fit_height()
            except tk.TclError:
                pass
        canvas = getattr(self, "_account_canvas", None)
        if canvas is not None:
            try:
                self._bind_wheel_tree(container, canvas)
            except tk.TclError:
                pass

    def _build_world_row(self, container, world: dict, index: int) -> None:
        row = tk.Frame(container, bg=ui.CARD_SOFT, padx=12, pady=10,
                       cursor="hand2")
        row.grid(row=index, column=0, sticky="ew",
                 pady=(0 if index == 0 else 6, 0))
        row.columnconfigure(1, weight=1)
        icon = self._world_icon(world, 44)
        if icon is not None:
            glyph = tk.Label(row, image=icon, bg=ui.CARD_SOFT, bd=0)
            glyph.image = icon
        else:
            glyph = tk.Label(row, text="▦", bg=ui.CARD_SOFT, fg=ui.MUTED,
                             font=ui.font(16), width=3)
        glyph.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 12))
        name = str(world.get("name") or world.get("folder") or "Мир")
        title = tk.Label(row, text=name, bg=ui.CARD_SOFT, fg=ui.FG,
                         font=ui.font(10, "bold"), anchor="w", justify="left")
        title.grid(row=0, column=1, sticky="w")
        subtitle = tk.Label(row, text=self._world_subtitle(world),
                            bg=ui.CARD_SOFT, fg=ui.MUTED, font=ui.font(8),
                            anchor="w", justify="left")
        subtitle.grid(row=1, column=1, sticky="w", pady=(2, 0))
        open_btn = ui.RoundedButton(
            row, text="Открыть", height=32, width=92,
            fill=ui.CARD, hover=ui.CARD_HOVER, fg=ui.FG, bg=ui.CARD_SOFT,
            font_=ui.font(8, "bold"),
            command=lambda w=dict(world): self._open_world_folder(w))
        open_btn.grid(row=0, column=2, rowspan=2, sticky="e", padx=(10, 0))
        for widget in (row, glyph, title, subtitle):
            widget.bind("<Button-1>",
                        lambda _e, w=dict(world): self._open_world_folder(w))
            try:
                widget.configure(cursor="hand2")
            except tk.TclError:
                pass

    # ------------------------------------------------------------- versions --
    def _on_loader_change(self) -> None:
        label = self.loader_var.get()
        self.loader = (LOADER_ORDER[LOADER_CHOICES.index(label)]
                       if label in LOADER_CHOICES else "vanilla")
        self.required_java = None
        self.loader_version = ""
        instance = self._active_instance()
        if instance:
            instance["loader"] = self.loader
            instance["loader_version"] = ""
            instance["fabric"] = self.loader == "fabric"
            instance["fabric_loader"] = ""
        self._update_chip()
        self._update_info()
        self._reload_versions()

    def _on_version_pick(self) -> None:
        instance = self._active_instance()
        if instance:
            instance["version"] = self.ver_var.get()
        if self.loader in MODDED_LOADERS:
            # Версия загрузчика привязана к версии игры — снова «авто».
            self.loader_version = ""
            if instance:
                instance["loader_version"] = ""
                instance["fabric_loader"] = ""
        self._shader_search_key = None
        self._resource_search_key = None
        self._integrity_report = None
        self._update_chip()
        self._update_info()
        self._probe_version()

    def _reload_versions(self) -> None:
        self.versions = []
        self.ver_combo.configure(values=[])
        self._set_status("Обновляю список версий…")
        threading.Thread(target=self._load_versions,
                         args=(self.loader, bool(self.snap_var.get())),
                         daemon=True).start()

    def _load_versions(self, loader: str, snapshots: bool) -> None:
        try:
            launcher = core.MinecraftLauncher(
                Path(self.cfg.get("game_dir", DEFAULT_GAME_DIR)))
            ids = launcher.loader_game_versions(loader, snapshots)
            self.q.put(("versions", {"ids": ids, "loader": loader}))
        except Exception as exc:  # noqa: BLE001
            self.q.put(("versions_error", (loader, str(exc))))

    def _probe_version(self) -> None:
        version = self.ver_var.get().strip()
        self.required_java = None
        if not version:
            return
        threading.Thread(target=self._probe_worker, args=(version,),
                         daemon=True).start()

    def _probe_worker(self, version: str) -> None:
        try:
            launcher = core.MinecraftLauncher(
                Path(self.cfg.get("game_dir", DEFAULT_GAME_DIR)))
            major = launcher.required_java(version)
        except Exception:  # noqa: BLE001 - нет сети/кэша — не критично
            major = None
        self.q.put(("req_java", (version, major)))

    # ----------------------------------------------------------------- java --
    def _detect_java(self) -> None:
        try:
            found = core.find_java_installations()
        except Exception:  # noqa: BLE001
            found = []
        try:
            known = {os.path.normcase(os.path.abspath(path))
                     for path, _major in found}
            for path in java_runtime.find_runtimes(self._java_root()):
                if os.path.normcase(os.path.abspath(path)) in known:
                    continue
                found.append((path, core._java_major(path)))
        except Exception:  # noqa: BLE001
            pass
        self.q.put(("java", found))

    def _browse_java(self) -> None:
        path = filedialog.askopenfilename(
            title="Выберите java.exe",
            filetypes=[("java.exe", "java.exe"), ("Все файлы", "*.*")])
        if not path:
            return
        self._set_status("Проверяю выбранную Java…")

        def work() -> None:
            major = core._java_major(path)
            self.q.put(("java_add", (path, major)))

        threading.Thread(target=work, daemon=True).start()

    def _java_root(self) -> Path:
        return self._game_root() / "launcher" / "java"

    def _download_java(self) -> None:
        if self._java_download:
            return
        major = int(self.required_java or 21)
        try:
            for path in java_runtime.find_runtimes(self._java_root()):
                found_major = core._java_major(path)
                if self._java_fits(found_major, major):
                    self.q.put(("java_add", (path, found_major)))
                    self._set_status("Java %d уже скачана" % found_major,
                                     ui.SUCCESS)
                    return
        except Exception:  # noqa: BLE001
            pass
        existing = java_runtime.find_java(
            java_runtime.runtime_dir(self._java_root(), major))
        if existing:
            self.q.put(("java_add", (existing, major)))
            self._set_status("Java %d уже скачана" % major, ui.SUCCESS)
            return
        self._java_download = True
        try:
            self.java_download_btn.configure(state="disabled",
                                             text="Скачиваю…")
        except (AttributeError, tk.TclError):
            pass
        self._set_status("Скачиваю Java %d с Adoptium…" % major)
        self._log("Загрузка Java %d (Eclipse Temurin)…" % major)

        def work() -> None:
            try:
                path, actual = java_runtime.install(
                    major, self._java_root(),
                    progress=lambda done, total: self.q.put(
                        ("java_progress", (done, total, major))),
                    log=lambda line: self.q.put(("log", line)))
                self.q.put(("java_done", (path, actual)))
            except java_runtime.JavaRuntimeError as exc:
                self.q.put(("java_error", str(exc)))
            except Exception as exc:  # noqa: BLE001
                self.q.put(("java_error", "Ошибка загрузки Java: %s" % exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_java_done(self, path: str, major) -> None:
        self._java_download = False
        try:
            self.java_download_btn.configure(state="normal",
                                             text="Скачать Java")
        except (AttributeError, tk.TclError):
            pass
        self.java_major[path] = major
        label = self._java_label(path, major)
        self.java_choices[label] = path
        try:
            self.java_combo.configure(values=list(self.java_choices))
        except tk.TclError:
            pass
        self.java_var.set(label)
        self.cfg["java_path"] = path
        self._save_config()
        self._set_status("Java %d установлена ✔" % (major or 0), ui.SUCCESS)
        self._update_info()

    def _on_java_error(self, text: str) -> None:
        self._java_download = False
        try:
            self.java_download_btn.configure(state="normal",
                                             text="Скачать Java")
        except (AttributeError, tk.TclError):
            pass
        self._set_status("Не удалось скачать Java", ui.DANGER)
        self._log("Java: " + text)
        messagebox.showerror("Java", text)

    # ---------------------------------------------------------------- start --
    def _start_game(self) -> None:
        if self.busy:
            return
        if self.account is not None:
            username = self.account.name
        else:
            username = self.nick_var.get().strip()
            if not re.match(r"^[A-Za-z0-9_]{3,16}$", username):
                messagebox.showwarning(
                    "Никнейм", "Ник: 3–16 символов, только латиница, цифры и _")
                self._show("settings")
                return
        version = self.ver_var.get().strip()
        if not version:
            messagebox.showwarning("Версия", "Выберите версию Minecraft")
            return
        instance = self._active_instance()
        java = self._instance_java(instance)
        if not java or not os.path.isfile(java):
            if not self._java_scanned:
                # Список Java ещё собирается — не показываем ложное
                # «Java не найдена», просто перезапускаем поиск.
                self._set_status("Ищу установленную Java…")
                self._log("Поиск Java ещё не завершён — повторяю сканирование.")
                threading.Thread(target=self._detect_java,
                                 daemon=True).start()
                return
            if messagebox.askyesno(
                    "Java",
                    "Java не найдена.\nСкачать Eclipse Temurin %d автоматически?"
                    % int(self.required_java or 21)):
                self._download_java()
            else:
                self._show("settings")
            return
        major = self.java_major.get(java) or core._java_major(java)
        if self.required_java and not self._java_fits(major, self.required_java):
            required = int(self.required_java)
            if messagebox.askyesno(
                    "Java",
                    "Версии %s требуется Java %s, а выбрана Java %s.\n"
                    "Скачать подходящую Java %d автоматически?"
                    % (version, self.required_java, major, required)):
                self._download_java()
                return
            if not messagebox.askyesno(
                    "Java",
                    "Продолжить запуск со старой Java %s?\n"
                    "Игра может не запуститься." % major):
                return

        self._save_config()
        self.busy = True
        self.play_btn.set_enabled(False)
        self.play_btn.set_text("Запуск…")
        self.progress.set(0)
        self.percent_var.set("")
        self._set_status("Подготовка…")

        threading.Thread(target=self._worker,
                         args=(version, username,
                               self._instance_memory(instance), java,
                               self.loader, self.loader_version,
                               self.account, self._instance_dir(),
                               self._instance_jvm_args(instance)),
                         daemon=True).start()

    def _worker(self, version: str, username: str, memory: int, java: str,
                loader: str, loader_version: str, account,
                game_dir: Path, jvm_user: list | None = None) -> None:
        try:
            launcher = core.MinecraftLauncher(
                self._game_root(), game_dir=game_dir,
                status=lambda text: self.q.put(("status", text)),
                progress=lambda done, total, text: self.q.put(
                    ("progress", done, total, text)),
                log=lambda line: self.q.put(("log", line)),
            )
            jvm_extra = None
            launch_account = None
            if account is not None:
                is_ms = bool(getattr(account, "is_microsoft", False))
                provider = "Microsoft" if is_ms else "Ely.by"
                self.q.put(("status", "Проверяю сессию %s…" % provider))
                try:
                    fresh = auth.restore(account)
                    self.q.put(("account", fresh))
                except auth.AuthError as exc:
                    if not exc.network:
                        raise core.LauncherError(
                            "Сессия %s истекла — войдите заново." % provider)
                    self.q.put(("log", "%s: %s (продолжаю с сохранённой "
                                       "сессией)"
                                % (provider, exc.message)))
                    fresh = account
                if is_ms:
                    launch_account = {
                        "name": fresh.name, "uuid": fresh.uuid,
                        "access_token": fresh.access_token,
                        "user_type": "msa", "xuid": fresh.xuid or "",
                        "clientid": fresh.client_id or "",
                    }
                else:
                    self.q.put(("status", "Готовлю authlib-injector…"))
                    jar = auth.ensure_injector(
                        launcher.launcher_dir,
                        log=lambda line: self.q.put(("log", line)))
                    jvm_extra = auth.jvm_args(jar)
                    launch_account = {"name": fresh.name, "uuid": fresh.uuid,
                                      "access_token": fresh.access_token,
                                      "user_type": "mojang"}
                username = fresh.name
            jvm_extra = list(jvm_extra or []) + list(jvm_user or [])
            if not jvm_extra:
                jvm_extra = None
            version_id = launcher.install_loader(loader, version,
                                                 loader_version, java)
            started = time.time()
            self.proc = launcher.run(version_id, username, memory, java,
                                     account=launch_account,
                                     jvm_extra=jvm_extra)
            proc = self.proc
            self.q.put(("launched", None))

            def monitor() -> None:
                try:
                    code = int(proc.wait())
                except Exception:  # noqa: BLE001
                    code = -1
                self.q.put(("game_exit", (code, str(game_dir), started)))

            threading.Thread(target=monitor, daemon=True).start()
        except core.LauncherError as exc:
            self.q.put(("error", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.q.put(("error", "Непредвиденная ошибка: %s" % exc))

    # ----------------------------------------------------------------- misc --
    def _open_game_dir(self) -> None:
        path = self._instance_dir()
        path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(path))  # type: ignore[attr-defined]

    def _set_status(self, text: str, color: str = ui.MUTED) -> None:
        self.status_color = color
        self.status_var.set(text)
        try:
            self.status_label.configure(fg=color)
            self.status_dot.configure(fg=color)
        except tk.TclError:
            pass
        card = getattr(self, "home_log_card", None)
        if card is not None:
            short = text if len(text) <= 48 else text[:47] + "…"
            card.set_subtitle(short)

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _log(self, line: str) -> None:
        text = self._format_log(line)
        if text is None:
            return
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 2500:
            self.log_text.delete("1.0", "%d.0" % (lines - 2000))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _format_log(self, line: str):
        """Превращает XML-события log4j в обычные строки; None — строку скрыть."""
        stripped = line.strip()
        if stripped.startswith("<?xml") or stripped.startswith("<log4j:Configuration"):
            return None
        if stripped.startswith("<log4j:Event"):
            level = re.search(r'level="([^"]+)"', stripped)
            thread = re.search(r'thread="([^"]+)"', stripped)
            self._xml_meta = (thread.group(1) if thread else "?",
                              level.group(1) if level else "?")
            return None
        if "<![CDATA[" in stripped:
            start = stripped.find("<![CDATA[") + 9
            end = stripped.find("]]>", start)
            text = stripped[start:end if end != -1 else None]
            if self._xml_meta:
                thread, level = self._xml_meta
                self._xml_meta = None
                return "[%s/%s] %s" % (thread, level, text)
            return text
        if stripped.startswith("</log4j") or stripped.startswith("<log4j"):
            return None
        return line

    def _on_close(self) -> None:
        self._save_config()
        if self._drain_id is not None:
            try:
                self.after_cancel(self._drain_id)
            except tk.TclError:
                pass
            self._drain_id = None
        self.destroy()

    # --------------------------------------------------------------- crash --
    def _show_crash_report(self, report: dict) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Разбор краша")
        dialog.configure(bg=ui.BG)
        dialog.transient(self)
        dialog.resizable(False, False)

        outer = tk.Frame(dialog, bg=ui.BG)
        outer.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(outer, text="Игра завершилась с ошибкой", bg=ui.BG,
                 fg=ui.DANGER, font=ui.font(13, "bold"), anchor="w").pack(
            fill="x")
        tk.Label(outer, text=report.get("title") or "Краш", bg=ui.BG,
                 fg=ui.FG, font=ui.font(10, "bold"), anchor="w",
                 justify="left", wraplength=560).pack(fill="x", pady=(6, 0))
        summary = report.get("summary") or ""
        if summary and summary != report.get("title"):
            tk.Label(outer, text=summary, bg=ui.BG, fg=ui.MUTED,
                     font=ui.font(9), anchor="w", justify="left",
                     wraplength=560).pack(fill="x", pady=(4, 0))
        tk.Label(outer, text="Код выхода: " + str(report.get("exit_code")),
                 bg=ui.BG, fg=ui.SUBTLE, font=ui.font(8), anchor="w").pack(
            fill="x", pady=(6, 0))

        advice = report.get("advice") or []
        if advice:
            box = tk.Frame(outer, bg=ui.CARD, padx=14, pady=10)
            box.pack(fill="x", pady=(10, 0))
            tk.Label(box, text="Что можно сделать", bg=ui.CARD, fg=ui.FG,
                     font=ui.font(9, "bold"), anchor="w").pack(fill="x")
            for line in advice[:5]:
                tk.Label(box, text="•  " + line, bg=ui.CARD, fg=ui.MUTED,
                         font=ui.font(9), anchor="w", justify="left",
                         wraplength=520).pack(fill="x", pady=(3, 0))

        details = report.get("details") or ""
        if details:
            tk.Label(outer, text="Подробности", bg=ui.BG, fg=ui.FG,
                     font=ui.font(9, "bold"), anchor="w").pack(
                fill="x", pady=(12, 4))
            holder = tk.Frame(outer, bg=ui.BG)
            holder.pack(fill="both", expand=True)
            text = tk.Text(holder, height=8, bg=ui.CARD, fg=ui.MUTED,
                           insertbackground=ui.FG, relief="flat", bd=0,
                           font=ui.font(8), wrap="word")
            text.pack(side="left", fill="both", expand=True)
            scroll = ttk.Scrollbar(holder, orient="vertical",
                                   command=text.yview,
                                   style="Vertical.TScrollbar")
            scroll.pack(side="right", fill="y")
            text.configure(yscrollcommand=scroll.set, state="normal")
            text.insert("1.0", details[-12000:])
            text.configure(state="disabled")

        buttons = tk.Frame(outer, bg=ui.BG)
        buttons.pack(fill="x", pady=(14, 0))
        target = report.get("crash_path") or report.get("log_path") or ""

        def open_log() -> None:
            path = target
            if path and os.path.exists(path):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                messagebox.showinfo("Краш", "Файл отчёта не найден.")

        def copy_details() -> None:
            try:
                self.clipboard_clear()
                self.clipboard_append(details or report.get("title") or "")
                self._set_status("Текст краша скопирован", ui.SUCCESS)
            except tk.TclError:
                pass

        if target:
            open_btn = ui.RoundedButton(
                buttons, text="Открыть лог", height=34, width=124,
                command=open_log)
            open_btn.pack(side="left")
        copy_btn = ui.RoundedButton(
            buttons, text="Скопировать", height=34, width=124,
            bg=ui.BG, fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            command=copy_details)
        copy_btn.pack(side="left", padx=(8, 0))
        close_btn = ui.RoundedButton(
            buttons, text="Закрыть", height=34, width=104,
            bg=ui.BG, fill=ui.CARD_SOFT, hover=ui.CARD_HOVER, fg=ui.FG,
            command=dialog.destroy)
        close_btn.pack(side="right")

        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        dialog.update_idletasks()
        width = max(600, dialog.winfo_reqwidth())
        height = min(620, dialog.winfo_reqheight())
        x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
        y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        dialog.geometry("%dx%d+%d+%d" % (width, height, x, y))
        ui.dark_titlebar(dialog)
        try:
            dialog.focus_set()
        except tk.TclError:
            pass

    # --------------------------------------------------------------- queue --
    def _drain(self) -> None:
        self._drain_id = None
        try:
            while True:
                message = self.q.get_nowait()
                self._handle(message)
        except queue.Empty:
            pass
        try:
            self._drain_id = self.after(100, self._drain)
        except tk.TclError:  # окно уже закрыто
            self._drain_id = None

    def _handle(self, msg: tuple) -> None:
        kind = msg[0]
        if kind == "versions":
            payload = msg[1]
            if (payload.get("loader") or "vanilla") != self.loader:
                return  # ответ устарел: пользователь уже сменил загрузчик
            ids = payload["ids"]
            self.versions = ids
            instance = self._active_instance()
            self.ver_combo.configure(values=ids)
            wanted = str(instance.get("version") or "") if instance else ""
            wanted = wanted or self.ver_var.get()
            changed = False
            if wanted in ids:
                self.ver_var.set(wanted)
            elif ids:
                self.ver_var.set(ids[0])
                changed = True
            if changed and self.loader in MODDED_LOADERS:
                self.loader_version = ""
                if instance:
                    instance["loader_version"] = ""
                    instance["fabric_loader"] = ""
            if instance and ids:
                instance["version"] = self.ver_var.get()
            suffix = self._loader_label() if self._is_modded() else ""
            self._set_status("Версий: %d%s" % (len(ids),
                                               (" • " + suffix) if suffix else ""))
            self._update_chip()
            self._update_info()
            self._probe_version()
            if self.current_screen == "mods":
                self._on_mods_open()
        elif kind == "versions_error":
            loader, error = msg[1]
            if loader != self.loader:
                return
            self._set_status("Список версий не загружен", ui.DANGER)
            self._log("Ошибка списка версий (%s): %s" % (loader, error))
        elif kind == "loader_versions":
            self._apply_loader_versions(*msg[1])
        elif kind == "java":
            self._set_java_list(msg[1], preferred=self.cfg.get("java_path", ""))
        elif kind == "login_ok":
            account = msg[1]
            self.account = account
            self._cancel_microsoft_login()
            self._persist_account()
            self._close_login()
            self._update_account_ui()
            provider = self._provider_name(account)
            self._log("Вход %s выполнен: %s (%s)"
                      % (provider, account.name, account.uuid))
            self._set_status("Вы вошли как %s" % account.name, ui.SUCCESS)
        elif kind == "ms_code":
            dialog = self.login_dialog
            if dialog is not None:
                try:
                    if hasattr(dialog, "show_code"):
                        dialog.show_code(msg[1])
                except tk.TclError:
                    pass
        elif kind == "login_error":
            error = msg[1]
            dialog = self.login_dialog
            if dialog is not None:
                try:
                    dialog.set_busy(False)
                    if error.needs_2fa and hasattr(dialog, "require_2fa"):
                        dialog.require_2fa()
                    else:
                        dialog.show_error(error.message)
                except tk.TclError:
                    pass
        elif kind == "skin_loaded":
            self._on_skin_loaded(*msg[1])
        elif kind == "skin_change_status":
            dialog = self._skin_dialog
            if dialog is not None:
                try:
                    if dialog.winfo_exists():
                        dialog.set_status(str(msg[1]))
                except tk.TclError:
                    pass
        elif kind == "skin_changed":
            self._on_skin_changed(*msg[1])
        elif kind == "skin_change_error":
            self._on_skin_change_error(msg[1])
        elif kind == "worlds":
            self._on_worlds_loaded(*msg[1])
        elif kind == "worlds_error":
            seq, _key, error = msg[1]
            if seq == self._worlds_seq:
                self._worlds_busy = False
                self._worlds = []
                self._render_account_worlds()
                self._log("Миры: не удалось прочитать список: %s" % error)
        elif kind == "account":
            account = msg[1]
            if account is not None and self.account is not None:
                self.account = account
                self._persist_account()
                self._update_account_ui()
                self._log("Сессия %s обновлена: %s"
                          % (self._provider_name(account), account.name))
        elif kind == "account_lost":
            self.account = None
            self._cancel_microsoft_login()
            self._persist_account()
            self._update_account_ui()
            self._log("Аккаунт: %s" % msg[1])
        elif kind == "java_add":
            path, major = msg[1]
            self.java_major[path] = major
            label = self._java_label(path, major)
            self.java_choices[label] = path
            self.java_combo.configure(values=list(self.java_choices))
            self.java_var.set(label)
            self._set_status("Готов к запуску")
            self._update_info()
        elif kind == "java_progress":
            done, total, major = msg[1]
            if total > 0:
                fraction = min(1.0, done / float(total))
                self.progress.set(fraction)
                self.percent_var.set("%d%%" % int(fraction * 100))
                self._set_status(
                    "Java %d — %.1f / %.1f МБ"
                    % (major, done / 1048576.0, total / 1048576.0))
        elif kind == "java_done":
            self._on_java_done(*msg[1])
        elif kind == "java_error":
            self._on_java_error(msg[1])
        elif kind == "req_java":
            version, major = msg[1]
            if version != self.ver_var.get():
                return
            self.required_java = major
            if not self.java_choices and major:
                # Если поиск Java ещё идёт, не торопимся с предложением
                # скачать: после сканирования _set_java_list сам выберет
                # подходящую Java или предложит загрузку.
                if not self._java_scanned:
                    return
                if (version and version != self._java_prompted
                        and not self._java_download):
                    self._java_prompted = version
                    if messagebox.askyesno(
                            "Java",
                            "Java не найдена.\nСкачать Eclipse Temurin %d "
                            "автоматически?" % int(major)):
                        self._download_java()
            else:
                self._auto_pick_java()
            self._update_info()
        elif kind == "mod_search":
            self._on_mod_search(*msg[1])
        elif kind == "mod_search_error":
            seq, text = msg[1]
            if seq == self.mod_search_seq:
                title = ("CurseForge" if self.mod_source == "curseforge"
                         else "Modrinth")
                self._set_status("%s недоступен" % title, ui.DANGER)
                self._log("%s: %s" % (title, text))
                self._show_mod_error(text)
        elif kind == "shader_search":
            self._on_shader_search(*msg[1])
        elif kind == "shader_search_error":
            seq, text = msg[1]
            if seq == self.shader_search_seq:
                self._set_status("Modrinth недоступен", ui.DANGER)
                self._log("Modrinth (шейдеры): %s" % text)
        elif kind == "shader_plan":
            self._on_shader_plan(*msg[1])
        elif kind == "shader_done":
            self._on_shader_done(*msg[1])
        elif kind == "shader_error":
            self._shader_installing = False
            self._set_status("Ошибка установки шейдера", ui.DANGER)
            self._log("Шейдеры: %s" % msg[1])
            messagebox.showerror("Шейдеры", msg[1])
        elif kind == "shader_loader_done":
            self._on_shader_loader_done(msg[1])
        elif kind == "shader_loader_error":
            self._on_shader_loader_error(msg[1])
        elif kind == "resource_search":
            self._on_resource_search(*msg[1])
        elif kind == "resource_search_error":
            seq, text = msg[1]
            if seq == self.resource_search_seq:
                self._set_status("Modrinth недоступен", ui.DANGER)
                self._log("Modrinth (ресурспаки): %s" % text)
        elif kind == "resource_done":
            self._on_resource_done(*msg[1])
        elif kind == "resource_error":
            self._on_resource_error(msg[1])
        elif kind == "optimization_done":
            self._on_optimization_done(msg[1])
        elif kind == "optimization_error":
            self._on_optimization_error(msg[1])
        elif kind == "fps_plan":
            self._on_fps_plan(*msg[1])
        elif kind == "fps_done":
            self._on_fps_done(*msg[1])
        elif kind == "fps_error":
            self._on_fps_error(msg[1])
        elif kind == "backup_done":
            self._on_backup_done(msg[1])
        elif kind == "backup_restored":
            self._on_backup_restored(msg[1])
        elif kind == "backup_error":
            self._on_backup_error(msg[1])
        elif kind == "backup_progress":
            done, total, text = msg[1]
            try:
                if total:
                    self.progress.set(done / float(total))
                    self.percent_var.set("%d%%" % int(done * 100 / total))
                self._set_status("Бэкап: " + self._short_text(text, 50))
            except tk.TclError:
                pass
        elif kind == "integrity_done":
            self._on_integrity_done(*msg[1])
        elif kind == "integrity_error":
            self._on_integrity_error(msg[1])
        elif kind == "integrity_progress":
            done, total, text = msg[1]
            try:
                if total:
                    self.progress.set(done / float(total))
                    self.percent_var.set("%d%%" % int(done * 100 / total))
                self._set_status("Проверка: " + self._short_text(str(text), 50))
            except tk.TclError:
                pass
        elif kind == "mrpack_progress":
            self._on_mrpack_progress(*msg[1])
        elif kind == "mrpack_done":
            self._on_mrpack_done(*msg[1])
        elif kind == "mrpack_error":
            self._on_mrpack_error(*msg[1])
        elif kind == "export_progress":
            done, total, text = msg[1]
            if total > 0:
                fraction = min(1.0, done / float(total))
                self.progress.set(fraction)
                self.percent_var.set("%d%%" % int(fraction * 100))
                self._set_status("Экспорт: " + self._short_text(str(text), 48))
        elif kind == "export_done":
            result = msg[1]
            self._export_busy = False
            self.progress.set(1.0)
            self.percent_var.set("100%")
            self._set_status("Сборка экспортирована ✔", ui.SUCCESS)
            self._log("Экспорт завершён: %d модов по ссылкам, "
                      "%d файлов в overrides"
                      % (int(result.get("files") or 0),
                         int(result.get("overrides") or 0)))
            messagebox.showinfo(
                "Экспорт сборки",
                "Сборка сохранена в .mrpack:\n%s\n\n"
                "Модов через Modrinth: %d\nВ overrides: %d файлов"
                % (result.get("dest") or "",
                   int(result.get("files") or 0),
                   int(result.get("overrides") or 0)))
        elif kind == "export_error":
            self._export_busy = False
            self.progress.set(0)
            self.percent_var.set("")
            self._set_status("Ошибка экспорта сборки", ui.DANGER)
            self._log("Экспорт сборки: " + str(msg[1]))
            messagebox.showerror("Экспорт сборки", str(msg[1]))
        elif kind == "launcher_update":
            self._on_launcher_update(msg[1])
        elif kind == "launcher_update_progress":
            self._on_launcher_update_progress(*msg[1])
        elif kind == "launcher_update_ready":
            self._on_launcher_update_ready(*msg[1])
        elif kind == "launcher_update_error":
            self._on_launcher_update_error(*msg[1])
        elif kind == "mods_installed":
            mods, path = msg[1]
            self._mods_scanning = False
            if path != str(self._mods_dir()):
                # Пока читали папку, сборку переключили — результат устарел.
                self._mods_rescan = False
                self._refresh_installed()
                return
            self.installed_mods = mods
            self.installed_ids = {m["id"].lower() for m in mods if m["id"]}
            self.installed_loaded = True
            valid = {self._mod_key(mod["path"]) for mod in mods}
            self.mod_updates = {
                key: update for key, update in self.mod_updates.items()
                if key in valid}
            try:
                self.mods_dir_label.configure(
                    text="Папка модов: " + self._short_text(path, 44))
                self.mod_tabs.set_label("installed",
                                        "Установленные (%d)" % len(mods))
            except tk.TclError:
                pass
            self._render_installed()
            self._update_mod_buttons()
            if self._mods_rescan:
                self._mods_rescan = False
                self._refresh_installed()
        elif kind == "mods_installed_icons":
            icons, path = msg[1]
            if path != str(self._mods_dir()):
                return
            self._installed_icons.update(icons)
            if self.installed_loaded:
                self._render_installed()
        elif kind == "mods_installed_error":
            self._mods_scanning = False
            self._log("Не удалось прочитать папку mods: %s" % msg[1])
            if self._mods_rescan:
                self._mods_rescan = False
                self._refresh_installed()
        elif kind == "mod_updates":
            entries, target = msg[1]
            self._updates_checking = False
            try:
                self.mod_check_btn.configure(state="normal",
                                             text="Проверить обновления")
            except (AttributeError, tk.TclError):
                pass
            if target != str(self._mods_dir()):
                return
            self.mod_updates = {self._mod_key(entry["path"]): entry
                                for entry in entries}
            self._render_installed()
            if entries:
                self._set_status("Доступны обновления: %d" % len(entries),
                                 ui.ACCENT)
                self._log("Найдены обновления модов: %d" % len(entries))
            else:
                self._set_status("Все моды актуальны ✔", ui.SUCCESS)
        elif kind == "mod_updates_error":
            text, target = msg[1]
            self._updates_checking = False
            try:
                self.mod_check_btn.configure(state="normal",
                                             text="Проверить обновления")
            except (AttributeError, tk.TclError):
                pass
            if target != str(self._mods_dir()):
                return
            self._set_status("Не удалось проверить обновления", ui.DANGER)
            self._log("Обновления модов: %s" % text)
        elif kind == "mods_updated":
            self._on_mods_updated(*msg[1])
        elif kind == "mod_plan":
            self._on_mod_plan(*msg[1])
        elif kind == "mod_installed":
            self._on_mod_installed(*msg[1])
        elif kind == "mod_error":
            hit, text = msg[1]
            self._set_status("Ошибка установки мода", ui.DANGER)
            self._log("Мод «%s»: %s" % (hit.get("title") or "", text))
            messagebox.showerror("Моды", text)
        elif kind == "ai_progress":
            self._set_status(msg[1])
        elif kind == "ai_checked":
            self._on_ai_checked(*msg[1])
        elif kind == "ai_plan":
            self._on_ai_plan(msg[1])
        elif kind == "ai_error":
            self._on_ai_error(msg[1])
        elif kind == "ai_built":
            self._on_ai_built(*msg[1])
        elif kind == "ai_built_error":
            self._on_ai_built_error(*msg[1])
        elif kind == "status":
            self._set_status(msg[1])
        elif kind == "progress":
            done, total, text = msg[1], msg[2], msg[3]
            if total > 0:
                fraction = min(1.0, done / total)
                self.progress.set(fraction)
                self.percent_var.set("%d%%" % int(fraction * 100))
            self._set_status("%s — %.1f / %.1f МБ" % (
                text, done / 1048576.0, total / 1048576.0))
        elif kind == "log":
            self._log(msg[1])
        elif kind == "launched":
            self.busy = False
            self.play_btn.set_enabled(True)
            self._update_hero()
            self.progress.set(1.0)
            self.percent_var.set("100%")
            self._set_status("Игра запущена ✔", ui.SUCCESS)
            self._log("=== Игра запущена ===")
        elif kind == "game_exit":
            code, game_dir, started = msg[1]
            self.proc = None
            self._log("=== Игра завершена (код %s) ===" % crash.exit_hex(code))
            report = crash.analyze(Path(game_dir), code, since=started)
            if report["found"]:
                self._set_status("Игра вылетела: %s" % report["title"],
                                 ui.DANGER)
                self._log("Краш: %s" % report["title"])
                self.after(120, lambda r=report: self._show_crash_report(r))
            else:
                self._set_status("Игра закрыта")
        elif kind == "error":
            self.busy = False
            self.play_btn.set_enabled(True)
            self._update_hero()
            self._set_status("Ошибка", ui.DANGER)
            self._log("ОШИБКА: " + msg[1])
            messagebox.showerror("Ошибка запуска", msg[1])

    @staticmethod
    def _java_fits(major, required) -> bool:
        """Подходит ли Java: новые версии требуют минимум, старые — точно."""
        if not required:
            return True
        if not major:
            return False
        if int(required) >= 17:
            return int(major) >= int(required)
        return int(major) == int(required)

    @staticmethod
    def _java_label(path: str, major) -> str:
        if major:
            return "Java %d — %s" % (major, path)
        return path

    def _set_java_list(self, found: list, preferred: str = "") -> None:
        self._java_scanned = True
        self.java_choices.clear()
        for path, major in found:
            self.java_major[path] = major
            self.java_choices[self._java_label(path, major)] = path
        if preferred and os.path.isfile(preferred) and preferred not in self.java_major:
            major = core._java_major(preferred)
            self.java_major[preferred] = major
            self.java_choices[self._java_label(preferred, major)] = preferred
        labels = list(self.java_choices)
        self.java_combo.configure(values=labels)
        if not labels:
            self._log("Java не найдена — нажмите «Скачать Java» "
                      "или укажите путь к java.exe")
            version = self.ver_var.get()
            if (self.required_java and version
                    and version != self._java_prompted
                    and not self._java_download):
                self._java_prompted = version
                if messagebox.askyesno(
                        "Java",
                        "Java не найдена.\nСкачать Eclipse Temurin %d "
                        "автоматически?" % int(self.required_java)):
                    self._download_java()
            return
        self._auto_pick_java()

    def _auto_pick_java(self) -> None:
        """Выбирает Java под требования версии, иначе сохранённую/самую новую."""
        if not self.java_choices:
            return
        required = self.required_java
        if required:
            for label, path in self.java_choices.items():
                if self.java_major.get(path) == required:
                    self.java_var.set(label)
                    self._update_info()
                    return
            for label, path in self.java_choices.items():
                if self._java_fits(self.java_major.get(path), required):
                    self.java_var.set(label)
                    self._update_info()
                    return
            self._log("Для версии %s нужна Java %s — подходящая не найдена"
                      % (self.ver_var.get(), required))
            version = self.ver_var.get()
            if (version and version != self._java_prompted
                    and not self._java_download):
                self._java_prompted = version
                if messagebox.askyesno(
                        "Java",
                        "Для версии %s нужна Java %s, но подходящая не "
                        "найдена.\nСкачать Eclipse Temurin %d автоматически?"
                        % (version, required, int(required))):
                    self._download_java()
        preferred = self.cfg.get("java_path") or ""
        for label, path in self.java_choices.items():
            if preferred and os.path.normcase(path) == os.path.normcase(preferred):
                self.java_var.set(label)
                self._update_info()
                return
        self.java_var.set(next(iter(self.java_choices)))
        self._update_info()


if __name__ == "__main__":
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "MCLauncher.Local.1")
        except Exception:  # noqa: BLE001
            pass
    app = LauncherApp()
    app.mainloop()
