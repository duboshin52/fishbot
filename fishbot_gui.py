import csv
import json
import os
import queue
import sys
import threading
import time
import webbrowser
from contextlib import redirect_stdout
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import fishbot
from license_manager import DEMO_SECONDS, DURATION_DAYS, LicenseManager, generate_key
from update_manager import UpdateManager
from version import APP_VERSION

BG = "#050d1a"
PANEL = "#0c1a2e"
PANEL_ALT = "#122743"
TEXT = "#e8f4ff"
MUTED = "#86a8ca"
ACCENT = "#38bdf8"
GREEN = "#34d399"
RED = "#fb7185"
BORDER = "#1e3a5f"
DEFAULT_UPDATE_REPO = "duboshin52/fishbot"
FOREVER_FISH = (
    "Сырая краснобородка",
    "Сырой черноперый луциан",
    "Сырой радужный лосось",
    "Сырой белочешуйный лосось",
    "Сырая мифрилоголовая форель",
    "Сырая блестящая мощь-рыба",
    "Молниевый угорь",
    "Каменный угорь",
    "Сырой летний окунь",
    "Сырой зимний кальмар",
    "Сырой пятнистый желтохвост",
)


class QueueWriter:
    def __init__(self, events):
        self.events = events

    def write(self, text):
        if text:
            self.events.put(("log", text))

    def flush(self):
        pass


class ProfileStore:
    def __init__(self):
        base = os.environ.get("FISHBOT_CONFIG_DIR")
        directory = Path(base) if base else Path(os.environ.get("APPDATA", str(Path.home()))) / "FishBot"
        self.path = directory / "profiles.json"

    def load(self):
        try:
            with self.path.open("r", encoding="utf-8") as file:
                data = json.load(file)
            return data if isinstance(data, dict) and data else {"Основной": {}}
        except (OSError, ValueError, TypeError):
            return {"Основной": {}}

    def save(self, profiles):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(profiles, file, ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)


class FishBotGUI:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.bot_thread = None
        self.stop_event = None
        self.pause_event = None
        self.started_at = None
        self.stop_deadline = None
        self.inputs = []
        self.profile_store = ProfileStore()
        self.profiles = self.profile_store.load()
        self.license = LicenseManager()
        self.license_checkpoint = 0.0

        root.title("FishBot — интеллектуальная рыбалка")
        root.geometry("920x1070")
        root.minsize(840, 760)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.set_icon()
        self.configure_styles()
        self.create_variables()
        self.draw_header()

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        self.fishing_tab = ttk.Frame(self.notebook, padding=14)
        self.settings_tab = ttk.Frame(self.notebook, padding=14)
        self.fish_tab = ttk.Frame(self.notebook, padding=14)
        self.telegram_tab = ttk.Frame(self.notebook, padding=14)
        self.profiles_tab = ttk.Frame(self.notebook, padding=14)
        self.activation_tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(self.fishing_tab, text="  Рыбалка  ")
        self.notebook.add(self.settings_tab, text="  Настройки  ")
        self.notebook.add(self.fish_tab, text="  Рыба  ")
        self.notebook.add(self.telegram_tab, text="  Telegram  ")
        self.notebook.add(self.profiles_tab, text="  Профили  ")
        self.notebook.add(self.activation_tab, text="  Активация  ")

        self.draw_fishing_tab()
        self.draw_settings_tab()
        self.draw_fish_tab()
        self.draw_telegram_tab()
        self.draw_profiles_tab()
        self.draw_activation_tab()
        self.refresh_profiles()
        first_profile = next(iter(self.profiles))
        self.profile_var.set(first_profile)
        self.apply_profile(first_profile)
        self.append_log("Готово к запуску. F12 — аварийный стоп, Ctrl+F12 — пауза.\n")
        self.root.after(100, self.process_events)
        self.root.after(4000, self.auto_check_updates)

    def create_variables(self):
        self.status_var = tk.StringVar(value="Готов к работе")
        self.elapsed_var = tk.StringVar(value="00:00:00")
        self.stats_casts_var = tk.StringVar(value="0")
        self.stats_bites_var = tk.StringVar(value="0")
        self.stats_ai_var = tk.StringVar(value="0")
        self.stats_tokens_var = tk.StringVar(value="0")
        self.api_token_var = tk.StringVar(value=fishbot.AI_API_KEY)
        self.api_url_var = tk.StringVar(value=fishbot.AI_BASE_URL)
        self.model_var = tk.StringVar(value=fishbot.AI_MODEL)
        self.update_repo_var = tk.StringVar(value=self.load_update_repo())
        self.ai_limit_var = tk.StringVar(value="")
        self.sens_var = tk.StringVar(value=str(fishbot.SENS))
        self.floor_var = tk.StringVar(value=str(fishbot.FLOOR))
        self.buff_var = tk.StringVar(value="")
        self.open_items_var = tk.StringVar(value=", ".join(fishbot.OPEN_ITEMS))
        self.auto_reply_var = tk.BooleanVar(value=True)
        self.bag_check_var = tk.BooleanVar(value=True)
        self.auto_open_items_var = tk.BooleanVar(value=True)
        self.eat_food_var = tk.BooleanVar(value=False)
        self.delete_fish_var = tk.BooleanVar(value=False)
        self.delete_items_var = tk.StringVar(value="")
        self.keep_fish_vars = {name: tk.BooleanVar(value=True) for name in FOREVER_FISH}
        self.test_mode_var = tk.BooleanVar(value=False)
        self.ai_control_var = tk.BooleanVar(value=True)
        self.ai_inventory_var = tk.BooleanVar(value=False)
        self.stop_after_var = tk.StringVar(value="")
        self.telegram_token_var = tk.StringVar(value=os.environ.get("TELEGRAM_BOT_TOKEN", ""))
        self.telegram_chat_var = tk.StringVar(value=os.environ.get("TELEGRAM_CHAT_ID", ""))
        self.telegram_status_var = tk.StringVar(value="Уведомления не настроены")
        self.profile_var = tk.StringVar()
        self.profile_name_var = tk.StringVar()
        self.license_status_var = tk.StringVar(value="Демо")
        self.license_days_var = tk.StringVar(value="7")
        self.generated_key_var = tk.StringVar()
        self.activation_key_var = tk.StringVar()

    def set_icon(self):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        icon = os.path.join(base, "fishbot.ico")
        if os.path.exists(icon):
            try:
                self.root.iconbitmap(icon)
            except tk.TclError:
                pass

    def configure_styles(self):
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=PANEL)
        style.configure("Stat.TFrame", background=PANEL_ALT)
        style.configure("Card.TLabelframe", background=PANEL, bordercolor=BORDER, relief="solid", borderwidth=1)
        style.configure("Card.TLabelframe.Label", background=PANEL, foreground=ACCENT,
                        font=("Segoe UI", 11, "bold"))
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("CardMuted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Big.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 19, "bold"))
        style.configure("StatBig.TLabel", background=PANEL_ALT, foreground=TEXT, font=("Segoe UI", 17, "bold"))
        style.configure("StatMuted.TLabel", background=PANEL_ALT, foreground=MUTED, font=("Segoe UI", 8, "bold"))
        style.configure("TEntry", fieldbackground="#081426", foreground=TEXT, insertcolor=ACCENT,
                        bordercolor=BORDER, padding=9)
        style.map("TEntry", fieldbackground=[("disabled", "#131d2c")])
        style.configure("TCombobox", fieldbackground="#0c1627", background=PANEL_ALT, foreground=TEXT,
                        arrowcolor=TEXT, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "#0c1627")],
                  selectbackground=[("readonly", "#0c1627")], selectforeground=[("readonly", TEXT)])
        style.configure("TButton", background=PANEL_ALT, foreground=TEXT, borderwidth=0,
                        padding=(14, 9), font=("Segoe UI", 10))
        style.map("TButton", background=[("active", "#243652"), ("disabled", "#152034")])
        style.configure("Accent.TButton", background="#2563eb", foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"), padding=(18, 10))
        style.map("Accent.TButton", background=[("active", "#3b82f6"), ("disabled", "#1e3a5f")])
        style.configure("Danger.TButton", background="#be123c", foreground="#ffffff",
                        font=("Segoe UI", 10, "bold"))
        style.map("Danger.TButton", background=[("active", "#e11d48"), ("disabled", "#4c1d2f")])
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT, font=("Segoe UI", 10))
        style.map("TCheckbutton", background=[("active", PANEL)])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(20, 11),
                        font=("Segoe UI", 10))
        style.map("TNotebook.Tab", background=[("selected", "#1d4ed8"), ("active", PANEL_ALT)],
                  foreground=[("selected", "#ffffff"), ("active", TEXT)])

    def draw_header(self):
        header = tk.Canvas(self.root, height=94, bg="#082f49", highlightthickness=0)
        header.pack(fill="x", padx=16, pady=(14, 12))

        def draw(event):
            header.delete("all")
            width = max(event.width, 600)
            for x in range(0, width, 8):
                ratio = x / width
                color = (int(15 + 3 * ratio), int(52 + 65 * ratio), int(94 + 67 * ratio))
                header.create_rectangle(x, 0, x + 8, 94, fill="#%02x%02x%02x" % color, outline="")
            for x in range(-30, width + 60, 110):
                header.create_arc(x, 66, x + 100, 104, start=0, extent=180, style="arc",
                                  outline="#38bdf8", width=2)
            header.create_oval(34, 27, 94, 67, fill="#38bdf8", outline="#7dd3fc", width=2)
            header.create_polygon(35, 34, 12, 20, 12, 75, 36, 61, fill="#0ea5e9", outline="#7dd3fc")
            header.create_polygon(56, 30, 69, 14, 80, 32, fill="#0ea5e9", outline="")
            header.create_oval(78, 36, 85, 43, fill="#f0f9ff", outline="")
            header.create_text(120, 28, text="FISHBOT", anchor="w", fill="#f0f9ff",
                               font=("Segoe UI", 23, "bold"))
            header.create_text(122, 61, text="SMART FISHING  /  OCEAN EDITION", anchor="w",
                               fill="#bae6fd", font=("Segoe UI", 9, "bold"))
            header.create_line(width - 160, 0, width - 160, 43, fill="#bae6fd", width=2)
            header.create_oval(width - 168, 39, width - 152, 56, fill="#f43f5e", outline="#fecdd3")
            header.create_arc(width - 172, 53, width - 150, 80, start=260, extent=150,
                              style="arc", outline="#bae6fd", width=2)

        header.bind("<Configure>", draw)
        status = tk.Label(header, textvariable=self.status_var, bg="#075985", fg="#ecfeff",
                          font=("Segoe UI", 10, "bold"), padx=14, pady=7)
        status.place(relx=1.0, x=-18, y=43, anchor="e")

    def card(self, parent, title, expandable=False):
        return ttk.LabelFrame(parent, text="  " + title + "  ", style="Card.TLabelframe", padding=10)

    def field(self, parent, row, label, variable, show=None, width=None):
        ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=4)
        entry = ttk.Entry(parent, textvariable=variable, show=show, width=width)
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        self.register_paste(entry)
        self.inputs.append(entry)
        return entry

    def register_paste(self, entry):
        entry.bind("<<Paste>>", self.paste_from_clipboard)
        entry.bind("<Control-KeyPress>", self.entry_control_key)
        entry.bind("<Shift-Insert>", self.paste_from_clipboard)

    def draw_fishing_tab(self):
        session = self.card(self.fishing_tab, "Сессия")
        session.pack(fill="x")
        session.columnconfigure(1, weight=1)
        self.start_button = ttk.Button(session, text="Запустить", style="Accent.TButton", command=self.start)
        self.start_button.grid(row=0, column=0, sticky="w")
        self.pause_button = ttk.Button(session, text="Пауза", command=self.toggle_pause, state="disabled")
        self.pause_button.grid(row=0, column=1, sticky="w", padx=8)
        self.stop_button = ttk.Button(session, text="Остановить", style="Danger.TButton",
                                      command=self.stop, state="disabled")
        self.stop_button.grid(row=0, column=2, sticky="w")
        ttk.Label(session, text="Время работы", style="CardMuted.TLabel").grid(row=1, column=0, sticky="w", pady=(16, 0))
        ttk.Label(session, textvariable=self.elapsed_var, style="Big.TLabel").grid(
            row=1, column=1, sticky="w", pady=(12, 0))
        ttk.Label(session, text="Автостоп, мин", style="Card.TLabel").grid(row=1, column=2, sticky="e", pady=(16, 0))
        self.stop_after_entry = ttk.Entry(session, textvariable=self.stop_after_var, width=8)
        self.stop_after_entry.grid(row=1, column=3, padx=(8, 0), pady=(16, 0))
        self.register_paste(self.stop_after_entry)
        self.inputs.append(self.stop_after_entry)
        for column, (title, variable) in enumerate((
            ("ЗАБРОСЫ", self.stats_casts_var), ("ПОКЛЁВКИ", self.stats_bites_var),
            ("ИИ-ЗАПРОСЫ", self.stats_ai_var), ("ТОКЕНЫ", self.stats_tokens_var),
        )):
            session.columnconfigure(column, weight=1)
            tile = ttk.Frame(session, style="Stat.TFrame", padding=(12, 7))
            tile.grid(row=2, column=column, sticky="ew", padx=(0 if column == 0 else 4, 0), pady=(14, 0))
            ttk.Label(tile, text=title, style="StatMuted.TLabel").pack(anchor="w")
            ttk.Label(tile, textvariable=variable, style="StatBig.TLabel").pack(anchor="w")

        ttk.Label(session, textvariable=self.license_status_var, style="CardMuted.TLabel").grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(12, 0))

        log_card = self.card(self.fishing_tab, "Журнал", expandable=True)
        log_card.pack(fill="both", expand=True, pady=(12, 0))
        self.log = tk.Text(log_card, wrap="word", state="disabled", bg="#08111f", fg="#cbd5e1",
                           relief="flat", font=("Consolas", 10), padx=10, pady=10, height=17)
        scrollbar = ttk.Scrollbar(log_card, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def draw_settings_tab(self):
        api = self.card(self.settings_tab, "SmartAPI")
        api.pack(fill="x")
        api.columnconfigure(1, weight=1)
        self.field(api, 0, "Токен", self.api_token_var, show="•")
        self.field(api, 1, "Адрес API", self.api_url_var)
        self.field(api, 2, "Основная модель", self.model_var)
        self.field(api, 3, "Лимит ИИ-запросов (пусто — без лимита)", self.ai_limit_var)
        self.field(api, 4, f"GitHub Releases (owner/repo), v{APP_VERSION}", self.update_repo_var)
        ttk.Button(api, text="Проверить обновление", command=self.check_updates).grid(row=4, column=2, padx=(8, 0))
        ttk.Button(api, text="Сайт SmartAPI", command=lambda: webbrowser.open("https://smartapi.pro/")).grid(
            row=0, column=2, padx=(8, 0))
        ttk.Button(api, text="Диагностика", command=self.run_diagnostics).grid(row=1, column=2, padx=(8, 0))

        fishing = self.card(self.settings_tab, "Действия и распознавание")
        fishing.pack(fill="x", pady=(12, 0))
        fishing.columnconfigure(1, weight=1)
        self.field(fishing, 0, "SENS", self.sens_var)
        self.field(fishing, 1, "FLOOR", self.floor_var)
        self.field(fishing, 2, "Клавиша бафа", self.buff_var)
        self.field(fishing, 3, "Открывать через запятую", self.open_items_var)

        options = self.card(self.settings_tab, "Режимы")
        options.pack(fill="x", pady=(12, 0))
        for text, variable, row, column in (
            ("ИИ-автоответ", self.auto_reply_var, 0, 0),
            ("Стоп при полной сумке (B)", self.bag_check_var, 0, 1),
            ("Открывать предметы после лута", self.auto_open_items_var, 1, 0),
            ("Тестовый режим без клавиш", self.test_mode_var, 1, 1),
            ("ИИ-управление: настройки, пауза, остановка", self.ai_control_var, 2, 0),
            ("Есть филе красноперки каждые 15 минут", self.eat_food_var, 2, 1),
        ):
            check = ttk.Checkbutton(options, text=text, variable=variable)
            check.grid(row=row, column=column, sticky="w", padx=(0, 28), pady=5)
            self.inputs.append(check)
        ttk.Label(options, text="Управление ограничено белым списком; произвольные клавиши ИИ недоступны.",
                  style="CardMuted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))

    def draw_fish_tab(self):
        card = self.card(self.fish_tab, "WoW Forever — что оставить в инвентаре")
        card.pack(fill="both", expand=True)
        card.columnconfigure(0, weight=1)
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="Галочка — оставить. Снятая позиция — удалить раз в час. "
                             "Список охватывает Азшару, Перевал Мертвого Ветра и другие высокоуровневые зоны.",
                  style="CardMuted.TLabel", wraplength=780).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        for index, name in enumerate(FOREVER_FISH):
            check = ttk.Checkbutton(card, text=name, variable=self.keep_fish_vars[name])
            check.grid(row=index // 2 + 1, column=index % 2, sticky="w", padx=(0, 20), pady=5)
            self.inputs.append(check)
        row = len(FOREVER_FISH) // 2 + 2
        delete_check = ttk.Checkbutton(card, text="Удалять снятые позиции во время перерыва", variable=self.delete_fish_var)
        delete_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(14, 6))
        self.inputs.append(delete_check)
        ai_check = ttk.Checkbutton(card, text="Полностью автономное удаление ИИ-мышью",
                                   variable=self.ai_inventory_var)
        ai_check.grid(row=row + 1, column=0, columnspan=2, sticky="w", pady=5)
        self.inputs.append(ai_check)
        self.field(card, row + 2, "Дополнительно удалять через запятую", self.delete_items_var)
        buttons = ttk.Frame(card, style="Card.TFrame")
        buttons.grid(row=row + 3, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Button(buttons, text="Оставить всё", command=lambda: self.set_all_fish(True)).pack(side="left")
        ttk.Button(buttons, text="Снять всё", command=lambda: self.set_all_fish(False)).pack(side="left", padx=8)

    def set_all_fish(self, keep):
        for variable in self.keep_fish_vars.values():
            variable.set(keep)

    def draw_telegram_tab(self):
        card = self.card(self.telegram_tab, "Уведомления в Telegram")
        card.pack(fill="x")
        card.columnconfigure(1, weight=1)
        self.field(card, 0, "Токен бота", self.telegram_token_var, show="•")
        self.field(card, 1, "Chat ID", self.telegram_chat_var)
        ttk.Button(card, text="Отправить тест", command=self.test_telegram).grid(row=2, column=1, sticky="w", pady=(10, 0))
        ttk.Label(card, textvariable=self.telegram_status_var, style="CardMuted.TLabel").grid(
            row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Label(card, style="CardMuted.TLabel", wraplength=780, text=(
            "Уведомления отправляются о запуске и остановке, полной сумке, шёпоте и критических ошибках. "
            "Токен Telegram не сохраняется в профили. Chat ID можно узнать через @userinfobot."
        )).grid(row=3, column=0, columnspan=2, sticky="w", pady=(16, 0))

    def draw_profiles_tab(self):
        card = self.card(self.profiles_tab, "Сохранённые профили")
        card.pack(fill="x")
        card.columnconfigure(1, weight=1)
        ttk.Label(card, text="Профиль", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=6)
        self.profile_combo = ttk.Combobox(card, textvariable=self.profile_var, state="readonly")
        self.profile_combo.grid(row=0, column=1, sticky="ew", pady=6)
        self.profile_combo.bind("<<ComboboxSelected>>", lambda event: self.apply_profile(self.profile_var.get()))
        ttk.Label(card, text="Название", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=6)
        name_entry = ttk.Entry(card, textvariable=self.profile_name_var)
        name_entry.grid(row=1, column=1, sticky="ew", pady=6)
        self.register_paste(name_entry)
        ttk.Button(card, text="Сохранить", style="Accent.TButton", command=self.save_profile).grid(
            row=2, column=0, sticky="w", pady=(10, 0))
        ttk.Button(card, text="Удалить", command=self.delete_profile).grid(row=2, column=1, sticky="w", pady=(10, 0))
        ttk.Label(card, text="Сохраняются настройки, но не API-токены.", style="CardMuted.TLabel").grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))

        report = self.card(self.profiles_tab, "Отчёт")
        report.pack(fill="x", pady=(12, 0))
        ttk.Button(report, text="Экспорт статистики в CSV", command=self.export_csv).pack(anchor="w")
        ttk.Label(report, text="Файл содержит забросы, поклёвки, ошибки, предметы и расход ИИ.",
                  style="CardMuted.TLabel").pack(anchor="w", pady=(10, 0))

    def draw_activation_tab(self):
        status = self.card(self.activation_tab, "Статус лицензии")
        status.pack(fill="x")
        ttk.Label(status, textvariable=self.license_status_var, style="Big.TLabel").pack(anchor="w")
        ttk.Label(status, text=f"Демо: {DEMO_SECONDS // 60} минут суммарного использования. "
                               "Активированная лицензия продлевается при вводе нового ключа.",
                  style="CardMuted.TLabel", wraplength=780).pack(anchor="w", pady=(8, 0))

        generator = self.card(self.activation_tab, "Генератор ключей")
        generator.pack(fill="x", pady=(12, 0))
        generator.columnconfigure(1, weight=1)
        ttk.Label(generator, text="Срок", style="Card.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=6)
        days = ttk.Combobox(generator, textvariable=self.license_days_var, state="readonly",
                            values=[str(day) for day in DURATION_DAYS], width=10)
        days.grid(row=0, column=1, sticky="w", pady=6)
        ttk.Label(generator, text="дней", style="CardMuted.TLabel").grid(row=0, column=2, sticky="w", padx=8)
        ttk.Button(generator, text="Сгенерировать", style="Accent.TButton", command=self.generate_license_key).grid(
            row=0, column=3, sticky="e")
        generated = ttk.Entry(generator, textvariable=self.generated_key_var, state="readonly")
        generated.grid(row=1, column=0, columnspan=4, sticky="ew", pady=8)
        ttk.Button(generator, text="Копировать ключ", command=self.copy_generated_key).grid(
            row=2, column=0, sticky="w")

        activation = self.card(self.activation_tab, "Ввод ключа активации")
        activation.pack(fill="x", pady=(12, 0))
        activation.columnconfigure(0, weight=1)
        key_entry = ttk.Entry(activation, textvariable=self.activation_key_var)
        key_entry.grid(row=0, column=0, sticky="ew", pady=6)
        self.register_paste(key_entry)
        ttk.Button(activation, text="Активировать", style="Accent.TButton", command=self.activate_license).grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(activation, text="Локальная активация без сервера. Генератор внутри приложения не является "
                                   "защитой от технически подготовленного обхода.",
                  style="CardMuted.TLabel", wraplength=780).grid(row=2, column=0, sticky="w", pady=(12, 0))

    def generate_license_key(self):
        key = generate_key(int(self.license_days_var.get()))
        self.generated_key_var.set(key)
        self.activation_key_var.set(key)
        self.append_log("Новый лицензионный ключ сгенерирован.\n")

    def copy_generated_key(self):
        key = self.generated_key_var.get()
        if key:
            self.root.clipboard_clear()
            self.root.clipboard_append(key)
            self.append_log("Лицензионный ключ скопирован в буфер обмена.\n")

    def activate_license(self):
        until = self.license.activate(self.activation_key_var.get())
        if until is None:
            self.append_log("Активация: неверный ключ или неподдерживаемый срок.\n")
            return
        date = time.strftime("%d.%m.%Y %H:%M", time.localtime(until))
        self.append_log(f"Лицензия активирована до {date}.\n")
        self.update_license_status()

    def update_license_status(self):
        remaining = self.license.remaining_seconds()
        now = time.time()
        if self.license.activated_until > now:
            days = int((remaining + 86399) // 86400)
            date = time.strftime("%d.%m.%Y", time.localtime(self.license.activated_until))
            text = f"Лицензия: {days} дн., до {date}"
        else:
            seconds = max(0, int(remaining))
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            text = f"Демо: {hours:02d}:{minutes:02d}:{seconds:02d} осталось"
        self.license_status_var.set(text)
        if self.bot_thread and self.bot_thread.is_alive():
            if remaining <= 0 and self.stop_event and not self.stop_event.is_set():
                self.append_log("Срок демо или лицензии истёк, бот останавливается.\n")
                fishbot.telegram_send("FishBot: срок демо или лицензии истёк, бот остановлен.")
                self.stop()
            elif time.monotonic() - self.license_checkpoint >= 30:
                self.license.checkpoint()
                self.license_checkpoint = time.monotonic()

    def refresh_profiles(self):
        values = list(self.profiles)
        self.profile_combo.configure(values=values)
        if not self.profile_var.get() and values:
            self.profile_var.set(values[0])

    def current_profile(self):
        return {
            "api_url": self.api_url_var.get(), "model": self.model_var.get(),
            "ai_limit": self.ai_limit_var.get(), "sens": self.sens_var.get(), "floor": self.floor_var.get(),
            "buff_key": self.buff_var.get(), "open_items": self.open_items_var.get(),
            "auto_reply": self.auto_reply_var.get(), "bag_check": self.bag_check_var.get(),
            "auto_open_items": self.auto_open_items_var.get(), "eat_food": self.eat_food_var.get(),
            "stop_after": self.stop_after_var.get(),
            "ai_control": self.ai_control_var.get(), "ai_inventory": self.ai_inventory_var.get(),
            "delete_fish": self.delete_fish_var.get(),
            "delete_items": self.delete_items_var.get(),
            "keep_fish": {name: variable.get() for name, variable in self.keep_fish_vars.items()},
            "telegram_chat_id": self.telegram_chat_var.get(),
        }

    def apply_profile(self, name):
        profile = self.profiles.get(name, {})
        values = {
            "api_url": fishbot.AI_BASE_URL, "model": fishbot.AI_MODEL, "ai_limit": "",
            "sens": str(fishbot.SENS), "floor": str(fishbot.FLOOR), "buff_key": "",
            "open_items": "Моллюск-болтун", "auto_reply": True, "bag_check": True,
            "auto_open_items": True, "eat_food": False, "stop_after": "", "ai_control": True, "ai_inventory": False,
            "delete_fish": False,
            "delete_items": "", "keep_fish": {},
            "telegram_chat_id": self.telegram_chat_var.get(),
        }
        values.update(profile)
        self.api_url_var.set(values["api_url"])
        self.model_var.set(values["model"])
        self.ai_limit_var.set(values["ai_limit"])
        self.sens_var.set(values["sens"])
        self.floor_var.set(values["floor"])
        self.buff_var.set(values["buff_key"])
        self.open_items_var.set(values["open_items"])
        self.auto_reply_var.set(bool(values["auto_reply"]))
        self.bag_check_var.set(bool(values["bag_check"]))
        self.auto_open_items_var.set(bool(values["auto_open_items"]))
        self.eat_food_var.set(bool(values["eat_food"]))
        self.ai_control_var.set(bool(values["ai_control"]))
        self.ai_inventory_var.set(bool(values["ai_inventory"]))
        self.delete_fish_var.set(bool(values["delete_fish"]))
        self.delete_items_var.set(values["delete_items"])
        for name, variable in self.keep_fish_vars.items():
            variable.set(bool(values["keep_fish"].get(name, True)))
        self.stop_after_var.set(values["stop_after"])
        self.telegram_chat_var.set(values["telegram_chat_id"])
        self.profile_name_var.set(name)

    def save_profile(self):
        name = self.profile_name_var.get().strip()
        if not name:
            self.append_log("Профиль: введите название.\n")
            return
        self.profiles[name] = self.current_profile()
        try:
            self.profile_store.save(self.profiles)
        except OSError as e:
            self.append_log(f"Профиль не сохранён: {type(e).__name__}\n")
            return
        self.profile_var.set(name)
        self.refresh_profiles()
        self.append_log(f"Профиль «{name}» сохранён без токенов.\n")

    def delete_profile(self):
        name = self.profile_var.get()
        if not name or not messagebox.askyesno("FishBot", f"Удалить профиль «{name}»?"):
            return
        self.profiles.pop(name, None)
        if not self.profiles:
            self.profiles["Основной"] = {}
        self.profile_store.save(self.profiles)
        self.refresh_profiles()
        self.profile_var.set(next(iter(self.profiles)))
        self.apply_profile(self.profile_var.get())

    def entry_control_key(self, event):
        if event.keycode in (86, 255):
            return self.paste_from_clipboard(event)
        return None

    def paste_from_clipboard(self, event):
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            return "break"
        entry = event.widget
        try:
            if entry.selection_present():
                entry.delete("sel.first", "sel.last")
        except tk.TclError:
            pass
        entry.insert("insert", text)
        return "break"

    def load_update_repo(self):
        path = self.profile_store.path.parent / "update.json"
        try:
            with path.open("r", encoding="utf-8") as file:
                return str(json.load(file).get("repo") or DEFAULT_UPDATE_REPO)
        except (OSError, ValueError, TypeError):
            return DEFAULT_UPDATE_REPO

    def save_update_repo(self):
        path = self.profile_store.path.parent / "update.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8") as file:
                json.dump({"repo": self.update_repo_var.get().strip()}, file, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def auto_check_updates(self):
        self.check_updates(silent=True)

    def check_updates(self, silent=False):
        repo = self.update_repo_var.get().strip()
        self.save_update_repo()
        if not repo:
            if not silent:
                self.append_log("Обновления: укажите репозиторий owner/repo в настройках.\n")
            return

        def work():
            try:
                release = UpdateManager(repo).check_latest()
                if release:
                    self.events.put(("update_available", release))
                elif not silent:
                    self.events.put(("log", "Обновлений нет: текущая версия последняя.\n"))
            except Exception as e:
                self.events.put(("log", f"Проверка обновлений: {type(e).__name__}: {e}\n"))
        threading.Thread(target=work, daemon=True).start()

    def download_update(self, release):
        repo = self.update_repo_var.get().strip()
        self.append_log(f"Скачивание версии {release['version']}...\n")

        def work():
            try:
                batch = UpdateManager(repo).download_and_stage(release)
                self.events.put(("update_ready", batch))
            except Exception as e:
                self.events.put(("log", f"Загрузка обновления: {type(e).__name__}: {e}\n"))
        threading.Thread(target=work, daemon=True).start()

    def another_instance_running(self):
        own_pids = {os.getpid(), os.getppid()}
        for name in ("fishbot.exe", "fishbot_fixed.exe"):
            if any(pid not in own_pids for pid in fishbot.find_pids(name)):
                return True
        return False

    def deletion_list(self):
        if not self.delete_fish_var.get():
            return []
        items = [name for name in FOREVER_FISH if not self.keep_fish_vars[name].get()]
        for item in (item.strip() for item in self.delete_items_var.get().split(",")):
            if item and item not in items:
                items.append(item)
        return items

    def validate_settings(self):
        try:
            sens = float(self.sens_var.get().replace(",", "."))
            floor = float(self.floor_var.get().replace(",", "."))
            ai_limit = int(self.ai_limit_var.get()) if self.ai_limit_var.get().strip() else 0
            stop_after = (float(self.stop_after_var.get().replace(",", "."))
                          if self.stop_after_var.get().strip() else None)
        except ValueError:
            raise ValueError("SENS, FLOOR, лимит ИИ и автостоп должны быть числами")
        if not 1.2 <= sens <= 6.0 or not 0.001 <= floor <= 0.05:
            raise ValueError("SENS: 1.2–6.0, FLOOR: 0.001–0.05")
        if ai_limit < 0 or (stop_after is not None and not 0 < stop_after <= 10080):
            raise ValueError("Некорректный лимит ИИ или автостоп")
        buff = self.buff_var.get().strip().lower()
        valid_buff = (not buff or (len(buff) == 1 and buff.isascii() and buff.isalnum()) or
                      (buff.startswith("f") and buff[1:].isdigit() and 1 <= int(buff[1:]) <= 12))
        if not valid_buff:
            raise ValueError("Клавиша бафа: одна клавиша или F1–F12")
        if self.delete_fish_var.get() and not self.deletion_list():
            raise ValueError("Снимите галочки с рыбы для удаления или заполните дополнительный список")
        if not self.api_url_var.get().strip().startswith(("https://", "http://")) or not self.model_var.get().strip():
            raise ValueError("Проверьте адрес API и модель")
        fishbot.SENS, fishbot.FLOOR = sens, floor
        return ai_limit, stop_after

    def start(self):
        if self.bot_thread and self.bot_thread.is_alive():
            return
        if self.another_instance_running():
            self.append_log("ОШИБКА: другой FishBot уже запущен.\n")
            return
        if not self.license.can_start():
            self.notebook.select(self.activation_tab)
            self.append_log("Демо или лицензия истекла. Введите новый ключ активации.\n")
            return
        try:
            ai_limit, stop_after = self.validate_settings()
        except ValueError as e:
            self.append_log(f"ОШИБКА: {e}\n")
            return
        items_to_delete = self.deletion_list()
        if items_to_delete and not self.test_mode_var.get():
            confirmed = messagebox.askyesno(
                "Необратимое удаление",
                "Во время перерывов макрос будет удалять: " + ", ".join(items_to_delete) + ". "
                "Удаление необратимо. Продолжить?",
            )
            if not confirmed:
                return
        self.license.start_session()
        self.license_checkpoint = time.monotonic()
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.started_at = time.monotonic()
        self.stop_deadline = self.started_at + stop_after * 60 if stop_after else None
        self.elapsed_var.set("00:00:00")
        fishbot.reset_stats()
        config = {
            "api_key": self.api_token_var.get().strip(), "base_url": self.api_url_var.get().strip(),
            "model": self.model_var.get().strip(), "buff_key": self.buff_var.get().strip().lower(),
            "auto_reply": self.auto_reply_var.get(), "bag_check": self.bag_check_var.get(),
            "auto_open_items": self.auto_open_items_var.get(), "eat_food": self.eat_food_var.get(),
            "open_items": [item.strip() for item in self.open_items_var.get().split(",") if item.strip()],
            "test_mode": self.test_mode_var.get(), "telegram_token": self.telegram_token_var.get().strip(),
            "telegram_chat_id": self.telegram_chat_var.get().strip(), "ai_limit": ai_limit,
            "ai_control": self.ai_control_var.get(), "ai_inventory": self.ai_inventory_var.get(),
            "delete_fish": bool(items_to_delete),
            "delete_items": items_to_delete,
        }
        fishbot.TELEGRAM_TOKEN = config["telegram_token"]
        fishbot.TELEGRAM_CHAT_ID = config["telegram_chat_id"]
        self.bot_thread = threading.Thread(target=self.bot_main, args=(config,), name="fishbot", daemon=True)
        self.set_inputs_state("disabled")
        self.start_button.configure(state="disabled")
        self.pause_button.configure(state="normal")
        self.stop_button.configure(state="normal")
        self.status_var.set("Запуск")
        self.bot_thread.start()

    def bot_main(self, config):
        failed = False
        with redirect_stdout(QueueWriter(self.events)):
            try:
                fishbot.run_bot(stop_event=self.stop_event, pause_event=self.pause_event, **config)
            except Exception as e:
                failed = True
                print(f"ОШИБКА: {type(e).__name__}: {e}")
                fishbot.telegram_send(f"FishBot: критическая ошибка {type(e).__name__}")
        self.events.put(("done", failed))

    def toggle_pause(self):
        if not self.pause_event:
            return
        if self.pause_event.is_set():
            self.pause_event.clear()
            self.pause_button.configure(text="Пауза")
            self.status_var.set("Работает")
            self.append_log("Работа продолжена.\n")
        else:
            self.pause_event.set()
            self.pause_button.configure(text="Продолжить")
            self.status_var.set("Пауза")
            self.append_log("Пауза. Нажмите «Продолжить» или Ctrl+F12.\n")

    def stop(self):
        self.stop_deadline = None
        if self.stop_event:
            self.stop_event.set()
            self.status_var.set("Остановка")
            self.stop_button.configure(state="disabled")

    def close(self):
        if self.stop_event:
            self.stop_event.set()
        self.license.end_session()
        self.root.destroy()

    def update_timer(self):
        self.update_license_status()
        if not self.started_at or not self.bot_thread or not self.bot_thread.is_alive():
            return
        elapsed = int(time.monotonic() - self.started_at)
        hours, remainder = divmod(elapsed, 3600)
        minutes, seconds = divmod(remainder, 60)
        self.elapsed_var.set(f"{hours:02d}:{minutes:02d}:{seconds:02d}")
        stats = fishbot.stats_snapshot()
        total_tokens = stats["ai_input_tokens"] + stats["ai_output_tokens"]
        self.stats_casts_var.set(str(stats["casts"]))
        self.stats_bites_var.set(str(stats["bites"]))
        self.stats_ai_var.set(str(stats["ai_calls"]))
        self.stats_tokens_var.set(str(total_tokens))
        if self.stop_deadline and time.monotonic() >= self.stop_deadline:
            self.stop_deadline = None
            self.append_log("Таймер: время истекло, бот останавливается.\n")
            fishbot.telegram_send("FishBot: время по таймеру истекло, бот останавливается.")
            self.stop()

    def process_events(self):
        self.update_timer()
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.append_log(value)
                elif kind == "telegram_status":
                    self.telegram_status_var.set("Подключено" if value else "Ошибка подключения")
                elif kind == "update_available":
                    if messagebox.askyesno(
                        "Обновление FishBot",
                        f"Доступна версия {value['version']} вместо {APP_VERSION}. Скачать и перезапустить?",
                    ):
                        self.download_update(value)
                elif kind == "update_ready":
                    try:
                        UpdateManager.install(value)
                    except Exception as e:
                        self.append_log(f"Установка обновления: {type(e).__name__}: {e}\n")
                    else:
                        self.close()
                elif kind == "done":
                    self.license.end_session()
                    self.stop_deadline = None
                    self.set_inputs_state("normal")
                    self.start_button.configure(state="normal")
                    self.pause_button.configure(state="disabled", text="Пауза")
                    self.stop_button.configure(state="disabled")
                    self.status_var.set("Ошибка — см. журнал" if value else "Остановлено")
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(100, self.process_events)

    def append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text)
        if int(self.log.index("end-1c").split(".")[0]) > 600:
            self.log.delete("1.0", "101.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def set_inputs_state(self, state):
        for widget in self.inputs:
            widget.configure(state=state)

    def run_diagnostics(self):
        self.append_log("Диагностика запущена, игровые клавиши не используются.\n")
        token, url = self.api_token_var.get().strip(), self.api_url_var.get().strip()

        def work():
            results = fishbot.run_diagnostics(token, url)
            for good, text in results:
                self.events.put(("log", f"[{'OK' if good else 'ОШИБКА'}] {text}\n"))
        threading.Thread(target=work, daemon=True).start()

    def test_telegram(self):
        token, chat_id = self.telegram_token_var.get().strip(), self.telegram_chat_var.get().strip()
        if not token or not chat_id:
            self.telegram_status_var.set("Укажите токен и Chat ID")
            return
        fishbot.TELEGRAM_TOKEN, fishbot.TELEGRAM_CHAT_ID = token, chat_id
        self.telegram_status_var.set("Отправка...")
        def work():
            good = fishbot.telegram_send("FishBot: тестовое уведомление Telegram.")
            self.events.put(("log", "Тест Telegram " + ("отправлен.\n" if good else "не удался.\n")))
            self.events.put(("telegram_status", good))
        threading.Thread(target=work, daemon=True).start()

    def export_csv(self):
        filename = filedialog.asksaveasfilename(
            title="Сохранить отчёт", defaultextension=".csv", initialfile="fishbot_report.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not filename:
            return
        stats = fishbot.stats_snapshot()
        try:
            with open(filename, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.writer(file, delimiter=";")
                writer.writerow(["Показатель", "Значение"])
                writer.writerow(["Время работы", self.elapsed_var.get()])
                for key, value in stats.items():
                    writer.writerow([key, value])
        except OSError as e:
            self.append_log(f"CSV не сохранён: {type(e).__name__}\n")
            return
        self.append_log(f"Отчёт сохранён: {filename}\n")


def main():
    root = tk.Tk()
    FishBotGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
