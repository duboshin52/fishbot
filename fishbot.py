"""Рыболовный бот для WoW в связке с аддоном MasterCraft: поклёвка определяется по звуку.

Подготовка: pip install pyautogui proc-tap numpy
  - автолут включён; в MasterCraft заброс и подсечка на клавише KEY
  - в игре: музыку и звуки окружения выключить, эффекты оставить погромче
  - бот слушает только звук процесса PROCESS, другие программы ему не мешают (нужна Windows 10 2004+)
  - новые фиолетовые личные сообщения получают автоответ через /r, пока игра видима
  - рыбалка продолжается при свёрнутой игре через фоновые нажатия её окну
Запуск: сначала игра, потом dist/fishbot.exe (или start.bat), за 5 секунд переключиться в игру.
Стоп: Ctrl+C в консоли или закрыть её окно.
"""
import base64
import ctypes
import io
import json
import os
import random
import subprocess
import threading
import time
from collections import deque
from contextlib import contextmanager
from ctypes import wintypes
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import pyautogui
from proctap import ProcessAudioCapture

PROCESS = "Wow.exe"  # процесс игры, чей звук слушаем
KEY = "space"  # клавиша MasterCraft: и заброс, и подсечка
SENS = 3.0     # всплеск = звук во столько раз громче фона; уменьшить, если пропускает поклёвки
FLOOR = 0.005  # мин. громкость всплеска (0..1), чтобы не срабатывать на шорох в тишине
SKIP = 3.0     # столько секунд после заброса не реагируем (звук заброса и падения поплавка)
CONFIRM = 2    # столько блоков по 50 мс подряд звук должен быть выше порога; увеличить, если срабатывает рано
TIMEOUT = 30   # макс. время ожидания поклёвки, с
BREAK_EVERY = (2700, 4200)  # перерыв через случайные 45–70 минут
BREAK_LEN = (120, 180)  # длина перерыва, с (случайная в этих пределах)
BLOCK = 0.05   # длина одного блока анализа, с

AUTO_REPLY = True
FALLBACK_REPLY = "привет, сейчас рыбачу, напиши что нужно, отвечу как освобожусь"
REPLY_COOLDOWN = 4.0  # минимальный интервал между автоответами, с
CHAT_POLL = 1.0        # как часто проверяем чат, с
CHAT_REGION = (0.0, 0.45, 0.40, 0.50)  # левый нижний чат: x, y, ширина, высота экрана
WHISPER_COLOR = (255, 128, 255)        # стандартный цвет личных сообщений WoW
COLOR_TOLERANCE = 40
MIN_NEW_PIXELS = 8     # отсекает дрожание отдельных пикселей при перерисовке экрана
EMBEDDED_API_KEY = ""
AI_API_KEY = EMBEDDED_API_KEY or os.environ.get("SMARTAPI_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
AI_BASE_URL = (os.environ.get("SMARTAPI_BASE_URL") or
               os.environ.get("OPENAI_BASE_URL", "https://api.smartapi.pro/v1")).rstrip("/")
AI_MODEL = os.environ.get("SMARTAPI_MODEL") or os.environ.get("OPENAI_MODEL", "claude-fable-5-2")
AI_TIMEOUT = 20
AI_HELPER = True
AI_CONTROL = True
HELPER_AFTER = 5       # после скольких неудачных циклов просим ИИ разобрать ситуацию
HELPER_COOLDOWN = 120  # минимальный интервал между обращениями помощника, с
BUFF_EVERY = (900, 1800)  # случайный интервал обновления бафа: 15–30 минут
EAT_ITEM_NAME = "Филе красноперки"
EAT_ITEM_EVERY = 900
BAG_CHECK_EVERY = 900  # проверка сумки раз в 15 минут
BAG_KEY = "b"
BAG_MODEL = os.environ.get("SMARTAPI_BAG_MODEL", "gemini-3.8-flash")
OPEN_ITEMS = ("Моллюск-болтун",)
DELETE_ITEMS = ("Каменный угорь",)
MAX_FAILURES = 20
TEST_MODE = False
AI_CALL_LIMIT = 0
TELEGRAM_TOKEN = ""
TELEGRAM_CHAT_ID = ""
CONTROL_PAUSED = threading.Event()
STATS_LOCK = threading.Lock()
SESSION_STATS = {
    "casts": 0, "bites": 0, "timeouts": 0, "no_casts": 0,
    "items_opened": 0, "bag_checks": 0, "ai_calls": 0,
    "ai_input_tokens": 0, "ai_output_tokens": 0,
}

# под RDP при свёрнутом/отключённом окне курсор «стоит» в (0,0) и fail-safe срабатывает ложно
pyautogui.FAILSAFE = False
KEYBOARD_LOCK = threading.Lock()
USER32 = ctypes.windll.user32
KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t))


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t))


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                ("wParamH", wintypes.WORD))


class INPUTUNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("data", INPUTUNION))


USER32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
USER32.SendInput.restype = wintypes.UINT
USER32.GetForegroundWindow.restype = wintypes.HWND
USER32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
USER32.AttachThreadInput.restype = wintypes.BOOL
USER32.BringWindowToTop.argtypes = [wintypes.HWND]
USER32.BringWindowToTop.restype = wintypes.BOOL
USER32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
USER32.SwitchToThisWindow.restype = None
USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
USER32.GetAsyncKeyState.restype = ctypes.c_short
USER32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
USER32.SetWindowsHookExW.restype = ctypes.c_void_p
USER32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
USER32.CallNextHookEx.restype = ctypes.c_ssize_t
USER32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
USER32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
USER32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
KERNEL32.GetCurrentThreadId.restype = wintypes.DWORD
KERNEL32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
KERNEL32.GetModuleHandleW.restype = ctypes.c_void_p
KERNEL32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
KERNEL32.CreateMutexW.restype = wintypes.HANDLE
KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]


def find_pids(name):
    """PID всех процессов с указанным именем exe."""
    out = subprocess.run(["tasklist", "/fi", f"imagename eq {name}", "/fo", "csv", "/nh"],
                         capture_output=True, text=True, errors="ignore",
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    pids = []
    for line in out.splitlines():
        parts = line.strip().strip('"').split('","')
        if len(parts) > 1 and parts[0].lower() == name.lower():
            pids.append(int(parts[1]))
    return pids


def find_pid(name):
    """PID процесса по имени exe, None если не запущен."""
    pids = find_pids(name)
    return pids[0] if pids else None


def reset_stats():
    with STATS_LOCK:
        for key in SESSION_STATS:
            SESSION_STATS[key] = 0


def stats_increment(key, amount=1):
    with STATS_LOCK:
        SESSION_STATS[key] = SESSION_STATS.get(key, 0) + amount


def stats_snapshot():
    with STATS_LOCK:
        return dict(SESSION_STATS)


def ai_request_allowed():
    with STATS_LOCK:
        if AI_CALL_LIMIT and SESSION_STATS["ai_calls"] >= AI_CALL_LIMIT:
            return False
        SESSION_STATS["ai_calls"] += 1
        return True


def record_ai_usage(result):
    usage = result.get("usage", {})
    stats_increment("ai_input_tokens", int(usage.get("prompt_tokens", 0) or 0))
    stats_increment("ai_output_tokens", int(usage.get("completion_tokens", 0) or 0))


def require_ai_request():
    if not ai_request_allowed():
        raise RuntimeError("достигнут лимит ИИ-запросов")


def telegram_send(text):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    request = Request(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
        data=urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": text}).encode("utf-8"),
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.load(response)
        return bool(result.get("ok"))
    except Exception as e:
        print(f"Telegram-уведомление не отправлено: {type(e).__name__}")
        return False


def notify(text):
    print(text)
    return telegram_send(text)


def find_game_window(pid):
    """Главное видимое окно процесса, включая свёрнутое."""
    result = []
    enum_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def enum_window(hwnd, _):
        window_pid = wintypes.DWORD()
        USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid and USER32.IsWindowVisible(hwnd):
            result.append(hwnd)
        return True

    USER32.EnumWindows(enum_type(enum_window), 0)
    return result[0] if result else None


@contextmanager
def game_focus(hwnd):
    previous = USER32.GetForegroundWindow()
    minimized = bool(USER32.IsIconic(hwnd))
    current_thread = KERNEL32.GetCurrentThreadId()
    previous_thread = USER32.GetWindowThreadProcessId(previous, None) if previous else 0
    game_thread = USER32.GetWindowThreadProcessId(hwnd, None)
    attached = []
    for thread_id in dict.fromkeys((previous_thread, game_thread)):
        if thread_id and thread_id != current_thread and USER32.AttachThreadInput(current_thread, thread_id, True):
            attached.append(thread_id)
    if minimized:
        USER32.ShowWindow(hwnd, 9)
        time.sleep(0.2)
    USER32.BringWindowToTop(hwnd)
    cursor = pyautogui.position()
    if previous != hwnd:
        USER32.SetForegroundWindow(hwnd)
        USER32.SwitchToThisWindow(hwnd, True)
        if USER32.GetForegroundWindow() != hwnd:
            rect = wintypes.RECT()
            USER32.GetWindowRect(hwnd, ctypes.byref(rect))
            x = (rect.left + rect.right) // 2
            y = rect.top + 15
            pyautogui.click(x, y)
            time.sleep(0.15)
    if USER32.GetForegroundWindow() != hwnd:
        raise RuntimeError("Не удалось активировать окно игры, команда отменена")
    time.sleep(0.08)
    try:
        yield
    finally:
        if minimized:
            USER32.ShowWindow(hwnd, 6)
        if previous and previous != hwnd:
            USER32.SetForegroundWindow(previous)
            if USER32.GetForegroundWindow() != previous:
                rect = wintypes.RECT()
                USER32.GetWindowRect(previous, ctypes.byref(rect))
                pyautogui.click((rect.left + rect.right) // 2, rect.top + 15)
        pyautogui.moveTo(cursor)
        for thread_id in reversed(attached):
            USER32.AttachThreadInput(current_thread, thread_id, False)


def send_chat_text(hwnd, text):
    text = text.lstrip()
    if TEST_MODE:
        print("Тестовый режим, команда не отправлена: " + text)
        return
    if hwnd:
        with game_focus(hwnd):
            pyautogui.press("enter")
            time.sleep(0.08)
            pyautogui.press("backspace", presses=255, interval=0.001)
            time.sleep(0.03)
            type_text(text)
            pyautogui.press("enter")
    else:
        pyautogui.press("enter")
        time.sleep(0.08)
        pyautogui.hotkey("ctrl", "a")
        pyautogui.press("backspace")
        time.sleep(0.03)
        paste_text(text)
        pyautogui.press("enter")


def open_caught_items(game_hwnd):
    with KEYBOARD_LOCK:
        for item in OPEN_ITEMS:
            send_chat_text(game_hwnd, "/use " + item)
            stats_increment("items_opened")
    print("открытие предметов из улова: " + ", ".join(OPEN_ITEMS))


def eat_food_item(game_hwnd):
    with KEYBOARD_LOCK:
        send_chat_text(game_hwnd, "/use " + EAT_ITEM_NAME)
    print("Употребление еды: " + EAT_ITEM_NAME)


def delete_items_command(item_name):
    escaped = item_name.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")
    return ('/run for b=0,4 do for s=1,C_Container.GetContainerNumSlots(b) do '
            f'local i=C_Container.GetContainerItemInfo(b,s) if i and i.itemName=="{escaped}" '
            'then C_Container.PickupContainerItem(b,s) DeleteCursorItem() end end end')


def delete_listed_items(game_hwnd):
    with KEYBOARD_LOCK:
        for item in DELETE_ITEMS:
            send_chat_text(game_hwnd, delete_items_command(item))
    print("Удаление предметов по списку: " + ", ".join(DELETE_ITEMS))


def read_block(tap):
    """Громкость (RMS) звука игры за следующие BLOCK секунд; 0, если данных не было."""
    end, buf = time.time() + BLOCK, []
    while (left := end - time.time()) > 0:
        data = tap.read(timeout=left)  # куски по ~10 мс: 48 кГц, стерео, float32
        if data:
            buf.append(data)
    if not buf:
        return 0.0
    return float(np.sqrt(np.mean(np.frombuffer(b"".join(buf), dtype=np.float32) ** 2)))


def type_text(text):
    """Вводит текст любой раскладки через Unicode-события клавиатуры Windows."""
    encoded = text.encode("utf-16-le")
    events = []
    for offset in range(0, len(encoded), 2):
        char = int.from_bytes(encoded[offset:offset + 2], "little")
        for flags in (0x0004, 0x0006):  # KEYEVENTF_UNICODE, затем KEYUP
            key = KEYBDINPUT(wVk=0, wScan=char, dwFlags=flags, time=0, dwExtraInfo=0)
            events.append(INPUT(type=1, data=INPUTUNION(ki=key)))
    if not events:
        return
    array = (INPUT * len(events))(*events)
    if USER32.SendInput(len(events), array, ctypes.sizeof(INPUT)) != len(events):
        raise ctypes.WinError()


def foreground_pid():
    """PID процесса, чьё окно сейчас активно."""
    pid = wintypes.DWORD()
    USER32.GetWindowThreadProcessId(USER32.GetForegroundWindow(), ctypes.byref(pid))
    return pid.value


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t))


class GlobalHotkeys:
    def __init__(self, stop_event, pause_event):
        self.stop_event = stop_event
        self.pause_event = pause_event
        self.thread_id = None
        self.hook = None
        self.hook_proc = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, name="global-hotkeys", daemon=True)

    def start(self):
        self.thread.start()
        self.ready.wait(2)

    def handle_key(self, code, message, data_pointer):
        if code == 0 and message in (0x0100, 0x0104):
            data = ctypes.cast(data_pointer, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if data.vkCode == 0x7B:
                if USER32.GetAsyncKeyState(0x11) & 0x8000:
                    if self.pause_event.is_set():
                        self.pause_event.clear()
                        print("Работа продолжена по Ctrl+F12.")
                    else:
                        self.pause_event.set()
                        print("Пауза по Ctrl+F12. Повторное нажатие продолжит работу.")
                else:
                    print("Аварийная остановка по F12.")
                    self.stop_event.set()
                return 1
        return USER32.CallNextHookEx(None, code, message, data_pointer)

    def run(self):
        self.thread_id = KERNEL32.GetCurrentThreadId()
        hook_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        self.hook_proc = hook_type(self.handle_key)
        self.hook = USER32.SetWindowsHookExW(13, self.hook_proc, KERNEL32.GetModuleHandleW(None), 0)
        if not self.hook:
            print("Не удалось установить глобальные F12/Ctrl+F12.")
        self.ready.set()
        msg = wintypes.MSG()
        while USER32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if self.hook:
            USER32.UnhookWindowsHookEx(self.hook)

    def stop(self):
        if self.thread_id and USER32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0):
            self.thread.join(timeout=2)


def acquire_instance_mutex():
    mutex = KERNEL32.CreateMutexW(None, False, "Local\\FishBotWoWAutoResponder")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        KERNEL32.CloseHandle(mutex)
        return None
    return mutex


CHAT_HISTORY = {}
CHAT_HISTORY_TTL = 3600


def ai_chat_completion(payload):
    require_ai_request()
    request = Request(
        AI_BASE_URL + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + AI_API_KEY, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=AI_TIMEOUT) as response:
        result = json.load(response)
    record_ai_usage(result)
    return result["choices"][0]["message"]["content"].strip()


def ai_chat_event(image):
    """Извлекает имя и текст последнего входящего шёпота, не отвечая на исходящие."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    screenshot = base64.b64encode(buffer.getvalue()).decode("ascii")
    payload = {
        "model": AI_MODEL,
        "max_tokens": 160,
        "temperature": 0.0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты читаешь чат World of Warcraft. Найди самое новое личное сообщение. "
                    "Если оно исходящее (Вы шепчете, You whisper, To, Кому) или после последнего "
                    "входящего уже был ответ, верни {\"action\":\"ignore\"}. Если оно входящее "
                    "(шепчет вам, whispers, From, От), верни {\"action\":\"reply\","
                    "\"sender\":\"точное имя отправителя\",\"message\":\"точный текст сообщения\"}. "
                    "Не выбирай старые сообщения. Если текст или отправитель не читаются — ignore."
                ),
            },
            {"role": "user", "content": [
                {"type": "text", "text": "Верни только JSON без markdown."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + screenshot}},
            ]},
        ],
    }
    text = ai_chat_completion(payload)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return {"action": "ignore"}
    try:
        event = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"action": "ignore"}
    if event.get("action") != "reply" or not str(event.get("sender", "")).strip() or not str(event.get("message", "")).strip():
        return {"action": "ignore"}
    return event


def ai_conversation_reply(sender, message):
    """Отвечает по существу с учётом последних реплик конкретного игрока."""
    now = time.time()
    history = CHAT_HISTORY.get(sender, [])
    if history and now - history[-1]["time"] > CHAT_HISTORY_TTL:
        history = []
    messages = [
        {
            "role": "system",
            "content": (
                "Ты ведёшь живой разговор с игроком World of Warcraft от имени пользователя, "
                "который сейчас рыбачит. Отвечай по существу на последнее сообщение и учитывай историю. "
                "Не повторяй шаблон и не говори просто «отвечу позже», если можно помочь сразу. "
                "Задавай уточняющий вопрос, если он нужен. Предлагай конкретные действия, когда уместно. "
                "Пиши естественно, дружелюбно, разговорно, с маленькой буквы, без идеальной канцелярщины, "
                "обычно 1-3 коротких предложения. Не упоминай ИИ, бота или автоответ. Не выдумывай факты."
            ),
        }
    ]
    messages.extend({"role": item["role"], "content": item["content"]} for item in history[-16:])
    messages.append({"role": "user", "content": message})
    reply = ai_chat_completion({
        "model": AI_MODEL,
        "max_tokens": 350,
        "temperature": 0.85,
        "messages": messages,
    })
    reply = " ".join(reply.split())[:400].strip()
    history.append({"role": "user", "content": message, "time": now})
    history.append({"role": "assistant", "content": reply, "time": now})
    CHAT_HISTORY[sender] = history[-16:]
    return reply


def ai_reply(image):
    """Читает шёпот и формирует ответ с памятью диалога по отправителю."""
    event = ai_chat_event(image)
    if event["action"] != "reply":
        return "IGNORE"
    return ai_conversation_reply(event["sender"].strip(), event["message"].strip())


def ai_fishing_advice(image, reason, failures):
    """Анализирует неудачи и возвращает одно разрешённое изменение настроек."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    screenshot = base64.b64encode(buffer.getvalue()).decode("ascii")
    payload = {
        "model": AI_MODEL,
        "max_tokens": 220,
        "temperature": 0.2,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты помощник рыболовного бота World of Warcraft. Анализируй скриншот и статистику. "
                    "Верни только JSON без markdown: {\"action\":\"continue|set_sens|set_floor|pause|stop\","
                    "\"value\":null,\"reason\":\"короткое объяснение на русском\"}. "
                    "set_sens разрешён от 1.2 до 6.0, set_floor от 0.001 до 0.05. "
                    "pause означает паузу 60 секунд. stop выбирай только при явной невозможности "
                    "продолжать рыбалку; при любом сомнении выбирай continue. "
                    "SENS ниже — чувствительнее к тихой поклёвке, выше — меньше ложных срабатываний. "
                    "FLOOR отсекает тихие звуки. Если причина не в звуке, выбирай continue и объясни, "
                    "что нужно изменить игроку. Не предлагай клавиши и не выдумывай содержимое скриншота."
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": (
                        f"Неполадок подряд: {failures}. Последняя причина: {reason}. "
                        f"Текущие SENS={SENS:.3f}, FLOOR={FLOOR:.4f}. Что делать?"
                    )},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + screenshot}},
                ],
            },
        ],
    }
    require_ai_request()
    request = Request(
        AI_BASE_URL + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + AI_API_KEY, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=AI_TIMEOUT) as response:
        result = json.load(response)
    record_ai_usage(result)
    text = result["choices"][0]["message"]["content"].strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return "continue", None, text[:300]
    try:
        advice = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return "continue", None, text[:300]
    action = advice.get("action", "continue")
    if action not in ("continue", "set_sens", "set_floor", "pause", "stop"):
        action = "continue"
    return action, advice.get("value"), str(advice.get("reason", "Без пояснения"))[:300]


def run_fishing_helper(pid, reason, failures):
    global SENS, FLOOR
    if not AI_HELPER or not AI_CONTROL or not AI_API_KEY or foreground_pid() != pid:
        return "continue"
    try:
        action, value, explanation = ai_fishing_advice(pyautogui.screenshot(), reason, failures)
        if action == "set_sens" and isinstance(value, (int, float)) and 1.2 <= value <= 6.0:
            SENS = float(value)
        elif action == "set_floor" and isinstance(value, (int, float)) and 0.001 <= value <= 0.05:
            FLOOR = float(value)
        print(f"ИИ-решение ({action}, {value}): {explanation} [SENS={SENS:.2f}, FLOOR={FLOOR:.4f}]")
        return action
    except Exception as e:
        print(f"ИИ-помощник недоступен: {type(e).__name__}: {e}")
        return "continue"


def run_diagnostics(api_key, base_url):
    """Безопасная проверка окружения без игровых клавиш и отправки сообщений."""
    results = []
    pid = find_pid(PROCESS)
    if not pid:
        results.append((False, f"{PROCESS} не запущен"))
    else:
        results.append((bool(find_game_window(pid)), f"{PROCESS}, PID {pid}, окно поиска"))
        try:
            with ProcessAudioCapture(pid) as tap:
                data = tap.read(timeout=1.0)
            results.append((True, "захват звука игры доступен" + (" (сейчас тихо)" if not data else "")))
        except Exception as e:
            results.append((False, f"захват звука: {type(e).__name__}"))
    try:
        image = pyautogui.screenshot()
        results.append((image.width > 0 and image.height > 0, f"скриншот экрана {image.width}x{image.height}"))
    except Exception as e:
        results.append((False, f"скриншот: {type(e).__name__}"))
    if not api_key:
        results.append((False, "SmartAPI-токен не указан"))
    else:
        try:
            request = Request(base_url.rstrip("/") + "/models",
                              headers={"Authorization": "Bearer " + api_key})
            with urlopen(request, timeout=10) as response:
                models = json.load(response).get("data", [])
            results.append((True, f"SmartAPI доступен, моделей: {len(models)}"))
        except Exception as e:
            results.append((False, f"SmartAPI: {type(e).__name__}"))
    return results


def ai_inventory_action(image, instruction):
    """Возвращает координаты нормированные к размеру экрана, а не произвольный текст."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    screenshot = base64.b64encode(buffer.getvalue()).decode("ascii")
    payload = {
        "model": BAG_MODEL,
        "max_tokens": 180,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": instruction},
            {"role": "user", "content": [
                {"type": "text", "text": "Проанализируй изображение и верни только JSON."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + screenshot}},
            ]},
        ],
    }
    require_ai_request()
    request = Request(
        AI_BASE_URL + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + AI_API_KEY, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=AI_TIMEOUT) as response:
        result = json.load(response)
    record_ai_usage(result)
    text = result["choices"][0]["message"]["content"].strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return {"action": "none"}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {"action": "none"}
    return data if isinstance(data, dict) else {"action": "none"}


def normalized_click(point):
    x, y = float(point["x"]), float(point["y"])
    if not 0 < x < 1 or not 0 < y < 1:
        raise ValueError("Координаты за пределами экрана")
    width, height = pyautogui.size()
    pyautogui.click(int(width * x), int(height * y))


def delete_inventory_with_ai(pid):
    """Один предмет из белого списка за проход, с обязательным подтверждением координат."""
    if not AI_API_KEY or foreground_pid() != pid:
        return
    try:
        with KEYBOARD_LOCK:
            pyautogui.press(BAG_KEY)
            try:
                time.sleep(0.8)
                image = pyautogui.screenshot()
                target = ai_inventory_action(image, (
                    "На скриншоте сумка WoW. Выбери один предмет из списка: " + ", ".join(DELETE_ITEMS) + ". "
                    "Верни JSON {\"action\":\"delete|none\",\"item\":\"точное имя из списка\","
                    "\"x\":0.5,\"y\":0.5,\"confidence\":0.95}. x,y — центр ячейки предмета "
                    "в долях ширины/высоты экрана от 0 до 1. Если предмета нет или не уверен — none."
                ))
                item = str(target.get("item", ""))
                confidence = float(target.get("confidence", 0))
                if (target.get("action") != "delete" or confidence < 0.85 or
                        item.casefold() not in {name.casefold() for name in DELETE_ITEMS}):
                    print("ИИ-мышь: подходящий предмет не найден или низкая уверенность, удаление отменено.")
                    return
                print(f"ИИ-мышь: перемещение предмета {item} за пределы сумки.")
                normalized_click(target)
                pyautogui.dragTo(20, 20, duration=0.35, button="left")
                time.sleep(0.5)
                dialog = pyautogui.screenshot()
                confirmation = ai_inventory_action(dialog, (
                    "Это диалог подтверждения удаления предмета WoW. Найди кнопку «Да» или «Yes», "
                    "не «Нет». Верни JSON {\"action\":\"confirm|none\",\"x\":0.5,\"y\":0.5,"
                    "\"confidence\":0.95}, где x,y — центр кнопки в долях экрана. Если диалога нет — none."
                ))
                if confirmation.get("action") == "confirm" and float(confirmation.get("confidence", 0)) >= 0.85:
                    normalized_click(confirmation)
                    print(f"ИИ-мышь: предмет {item} удалён.")
                else:
                    pyautogui.press("escape")
                    print("ИИ-мышь: подтверждение не распознано, удаление отменено.")
            finally:
                pyautogui.press(BAG_KEY)
                time.sleep(0.2)
    except Exception as e:
        print(f"ИИ-мышь: ошибка {type(e).__name__}: {e}")


def ai_bag_full(image):
    """Проверяет открытую сумку лёгкой vision-моделью; при сомнении не останавливает бота."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    screenshot = base64.b64encode(buffer.getvalue()).decode("ascii")
    payload = {
        "model": BAG_MODEL,
        "max_tokens": 120,
        "temperature": 0.0,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты проверяешь сумку World of Warcraft по скриншоту. Верни только JSON без markdown: "
                    "{\"full\":true,\"confidence\":0.95,\"reason\":\"коротко на русском\"}. "
                    "full=true ставь только если открытая сумка видна и ВСЕ её ячейки заняты предметами. "
                    "Если есть хотя бы одна пустая ячейка, сумка не открыта или видимости недостаточно, "
                    "ставь full=false. Не угадывай скрытые ячейки."
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Проверь, заполнена ли видимая сумка полностью."},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + screenshot}},
                ],
            },
        ],
    }
    require_ai_request()
    request = Request(
        AI_BASE_URL + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + AI_API_KEY, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=AI_TIMEOUT) as response:
        result = json.load(response)
    record_ai_usage(result)
    text = result["choices"][0]["message"]["content"].strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return False, text[:300]
    try:
        report = json.loads(text[start:end + 1])
        confidence = float(report.get("confidence", 0))
    except (json.JSONDecodeError, TypeError, ValueError):
        return False, text[:300]
    full = bool(report.get("full")) and confidence >= 0.8
    return full, str(report.get("reason", "Без пояснения"))[:300]


def check_bag(pid):
    if TEST_MODE or not AI_API_KEY or foreground_pid() != pid:
        return None
    try:
        print("проверка сумки")
        with KEYBOARD_LOCK:
            pyautogui.press(BAG_KEY)
            try:
                time.sleep(0.8)
                image = pyautogui.screenshot()
            finally:
                pyautogui.press(BAG_KEY)
                time.sleep(0.2)
        stats_increment("bag_checks")
        full, reason = ai_bag_full(image)
        if full:
            notify(f"FishBot: сумка заполнена, бот останавливается. {reason}")
        else:
            print(f"Сумка не заполнена или результат неуверенный: {reason}")
        return full
    except Exception as e:
        print(f"проверка сумки не удалась: {type(e).__name__}: {e}")
        return False


def whisper_mask(image):
    """Маска пикселей стандартного фиолетового цвета личных сообщений."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    color = np.array(WHISPER_COLOR, dtype=np.int16)
    return np.max(np.abs(rgb - color), axis=2) <= COLOR_TOLERANCE


class AutoResponder:
    def __init__(self, game_pid, pause_event=None):
        self.game_pid = game_pid
        self.pause_event = pause_event
        self.previous = None
        self.last_reply = 0.0
        self.error_reported = False
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, name="auto-reply", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)

    def capture_chat(self):
        width, height = pyautogui.size()
        x, y, w, h = CHAT_REGION
        region = (int(width * x), int(height * y), int(width * w), int(height * h))
        image = pyautogui.screenshot(region=region)
        return image, whisper_mask(image)

    def reply(self, image):
        text = FALLBACK_REPLY
        if AI_API_KEY:
            try:
                text = ai_reply(image)
            except Exception as e:
                print(f"ИИ-ответ не получен, сообщение пропущено: {type(e).__name__}: {e}")
                return
            if not text:
                print("ИИ вернул пустой ответ, сообщение пропущено.")
                return
            if text.strip().upper() == "IGNORE":
                print("Собственное исходящее сообщение: повторный ответ не нужен.")
                return
            text = text.lower()
        if self.stop_event.is_set():
            return
        with KEYBOARD_LOCK:
            if self.stop_event.is_set():
                return
            hwnd = find_game_window(self.game_pid)
            send_chat_text(hwnd, "/r " + text)
        print(f"личное сообщение: автоответ отправлен: {text}")
        telegram_send(f"FishBot: пришёл шёпот, отправлен ответ: {text}")

    def run(self):
        print("Автоответ включён: слежу за личными сообщениями, пока активно окно игры.")
        if not AI_API_KEY:
            print("API-токен не задан: автоответ использует резервный текст без ИИ.")
        while not self.stop_event.is_set():
            try:
                if self.pause_event and self.pause_event.is_set():
                    self.previous = None
                    self.stop_event.wait(CHAT_POLL)
                    continue
                if foreground_pid() != self.game_pid:
                    self.previous = None
                    self.stop_event.wait(CHAT_POLL)
                    continue
                image, current = self.capture_chat()
                if self.previous is not None and self.previous.shape == current.shape:
                    added = int(np.count_nonzero(current & ~self.previous))
                    now = time.monotonic()
                    if added >= MIN_NEW_PIXELS and now - self.last_reply >= REPLY_COOLDOWN:
                        self.previous = current
                        self.reply(image)
                        self.last_reply = time.monotonic()
                self.previous = current
                self.error_reported = False
            except Exception as e:
                self.previous = None
                if not self.error_reported:
                    print(f"автоответ временно не работает: {type(e).__name__}: {e}")
                    self.error_reported = True
            self.stop_event.wait(CHAT_POLL)


def press_key(key, game_hwnd=None):
    if TEST_MODE:
        return
    with KEYBOARD_LOCK:
        if game_hwnd and USER32.GetForegroundWindow() != game_hwnd:
            with game_focus(game_hwnd):
                pyautogui.press(key)
        else:
            pyautogui.press(key)


def sleep_bot(seconds, stop_event):
    if stop_event is None:
        time.sleep(seconds)
        return True
    return not stop_event.wait(seconds)


def wait_bite(tap, stop_event=None):
    """Слушаем звук игры и ждём резкого всплеска громкости."""
    while tap.read(timeout=0):
        pass  # выбрасываем звук, накопившийся в очереди до заброса
    hist, peak, cast_peak, start, loud, limit = deque(maxlen=20), 0.0, 0.0, time.time(), 0, 0.0
    while time.time() - start < TIMEOUT and not (stop_event and stop_event.is_set()):
        vol = read_block(tap)
        # фон = медиана за последнюю секунду: один случайный громкий звук порог не задирает
        limit = float(np.median(hist)) * SENS + FLOOR if hist else 0
        if time.time() - start <= SKIP:
            cast_peak = max(cast_peak, vol)
        elif cast_peak < FLOOR:
            # shortcut: заброс проверяем по звуку; звук ошибки («не могу») тоже сойдёт за заброс,
            # тогда бот прождёт TIMEOUT. Если мешает — проверять полосу применения на экране.
            print(f"заброса не было (громкость {cast_peak:.4f}), пробую снова")
            return False, "no_cast"
        elif len(hist) == hist.maxlen:
            peak = max(peak, vol)
            # одиночный щелчок (50 мс) — не поклёвка: всплеск длится дольше
            loud = loud + 1 if vol > limit else 0
            if loud >= CONFIRM:
                print(f"поклёвка на {time.time() - start:.1f} с: {vol:.4f} (порог {limit:.4f})")
                return True, "bite"
            if loud:
                continue  # громкие блоки в фон не записываем, иначе всплеск сам поднимет порог
        hist.append(vol)
    stopped = stop_event and stop_event.is_set()
    if not stopped:
        print(f"поклёвки не было: макс. громкость {peak:.4f}, порог {limit:.4f}")
    return False, "stopped" if stopped else "timeout"


def run_bot(stop_event=None, api_key=None, base_url=None, model=None, buff_key="",
            auto_reply=True, bag_check=True, auto_open_items=True, eat_food=False, delete_fish=False, delete_items=None, open_items=None,
            test_mode=False, telegram_token="", telegram_chat_id="", ai_limit=0, pause_event=None,
            ai_control=True, ai_inventory=False):
    mutex = acquire_instance_mutex()
    if mutex is None:
        raise RuntimeError("Другой FishBot уже работает. Закройте его перед запуском нового.")
    try:
        _run_bot(stop_event=stop_event, api_key=api_key, base_url=base_url, model=model,
                 buff_key=buff_key, auto_reply=auto_reply, bag_check=bag_check,
                 auto_open_items=auto_open_items, eat_food=eat_food, delete_fish=delete_fish, delete_items=delete_items,
                 open_items=open_items, test_mode=test_mode,
                 telegram_token=telegram_token, telegram_chat_id=telegram_chat_id,
                 ai_limit=ai_limit, pause_event=pause_event, ai_control=ai_control, ai_inventory=ai_inventory)
    finally:
        KERNEL32.CloseHandle(mutex)


def _run_bot(stop_event=None, api_key=None, base_url=None, model=None, buff_key="",
             auto_reply=True, bag_check=True, auto_open_items=True, eat_food=False, delete_fish=False, delete_items=None, open_items=None,
             test_mode=False, telegram_token="", telegram_chat_id="", ai_limit=0, pause_event=None,
            ai_control=True, ai_inventory=False):
    global AI_API_KEY, AI_BASE_URL, AI_MODEL, OPEN_ITEMS, DELETE_ITEMS, TEST_MODE
    global TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, AI_CALL_LIMIT, CONTROL_PAUSED, AI_CONTROL
    AI_CONTROL = ai_control
    if stop_event is None:
        stop_event = threading.Event()
    CONTROL_PAUSED = pause_event or threading.Event()
    CONTROL_PAUSED.clear()
    TEST_MODE = test_mode
    AI_CALL_LIMIT = max(0, int(ai_limit))
    TELEGRAM_TOKEN = telegram_token.strip()
    TELEGRAM_CHAT_ID = telegram_chat_id.strip()
    if open_items is not None:
        OPEN_ITEMS = tuple(item.strip() for item in open_items if item.strip())
    if delete_items is not None:
        DELETE_ITEMS = tuple(item.strip() for item in delete_items if item.strip())
    reset_stats()
    if api_key is not None:
        AI_API_KEY = api_key.strip()
    if base_url is not None:
        AI_BASE_URL = base_url.strip().rstrip("/")
    if model is not None:
        AI_MODEL = model.strip()

    pid = find_pid(PROCESS)
    if pid is None:
        raise RuntimeError(f"Процесс {PROCESS} не найден: сначала запустите игру (или поправьте PROCESS).")
    game_hwnd = find_game_window(pid)
    if game_hwnd is None:
        raise RuntimeError(f"Окно {PROCESS} не найдено.")
    # process loopback: записываем только звук игры, остальные программы не слышны
    with ProcessAudioCapture(pid) as tap:
        responder = AutoResponder(pid, CONTROL_PAUSED) if auto_reply and AUTO_REPLY else None
        hotkeys = GlobalHotkeys(stop_event, CONTROL_PAUSED)
        try:
            print(f"Бот запущен, слушаю {PROCESS} (PID {pid}). Переключитесь в игру, начинаю через 5 секунд. "
                  "Стоп: кнопка остановки, F12 или закрыть окно. Пауза: Ctrl+F12.")
            print("Игру можно сворачивать: для нажатий окно кратковременно активируется и сворачивается обратно. Автоответ читает чат, когда игра видима.")
            if test_mode:
                print("Тестовый режим: игровые клавиши и команды чата не отправляются.")
            telegram_send("FishBot запущен.")
            hotkeys.start()
            if not sleep_bot(5, stop_event):
                return
            if responder:
                responder.start()
            next_break = time.time() + random.uniform(*BREAK_EVERY)
            next_buff = time.time() + random.uniform(20, 45) if buff_key else float("inf")
            next_bag = time.time() - 1 if bag_check else float("inf")
            next_eat_food = time.time() + EAT_ITEM_EVERY if eat_food else float("inf")
            failures, consecutive_failures, last_helper = 0, 0, 0.0
            while not stop_event.is_set():
                if CONTROL_PAUSED.is_set():
                    stop_event.wait(0.2)
                    continue
                if time.time() > next_break:
                    pause = random.uniform(*BREAK_LEN)
                    print(f"перерыв {pause / 60:.1f} мин")
                    if delete_fish and DELETE_ITEMS:
                        if ai_inventory:
                            delete_inventory_with_ai(pid)
                        else:
                            delete_listed_items(game_hwnd)
                        if not sleep_bot(random.uniform(0.2, 0.5), stop_event):
                            break
                    if not sleep_bot(pause, stop_event):
                        break
                    next_break = time.time() + random.uniform(*BREAK_EVERY)
                if time.time() > next_bag:
                    bag_full = check_bag(pid)
                    if bag_full:
                        break
                    next_bag = time.time() + (60 if bag_full is None else BAG_CHECK_EVERY)
                if time.time() > next_eat_food:
                    eat_food_item(game_hwnd)
                    next_eat_food = time.time() + EAT_ITEM_EVERY
                    if not sleep_bot(random.uniform(12, 15), stop_event):
                        break
                if time.time() > next_buff:
                    print("обновление бафа с панели команд")
                    press_key(buff_key, game_hwnd)
                    next_buff = time.time() + random.uniform(*BUFF_EVERY)
                    if not sleep_bot(random.uniform(0.4, 0.9), stop_event):
                        break
                stats_increment("casts")
                press_key(KEY, game_hwnd)
                bite, reason = wait_bite(tap, stop_event)
                if bite:
                    stats_increment("bites")
                    failures = consecutive_failures = 0
                    if not sleep_bot(random.uniform(0.18, 0.55), stop_event):
                        break
                    press_key(KEY, game_hwnd)
                    if not sleep_bot(random.uniform(1.2, 2.2), stop_event):  # автолут
                        break
                    if auto_open_items and OPEN_ITEMS:
                        open_caught_items(game_hwnd)
                        if not sleep_bot(random.uniform(0.3, 0.8), stop_event):
                            break
                else:
                    if reason == "stopped":
                        break
                    stats_increment("timeouts" if reason == "timeout" else "no_casts")
                    failures += 1
                    consecutive_failures += 1
                    if consecutive_failures >= MAX_FAILURES:
                        notify("FishBot остановлен: 20 последовательных неудачных циклов.")
                        break
                    if failures >= HELPER_AFTER and time.time() - last_helper >= HELPER_COOLDOWN:
                        action = run_fishing_helper(pid, reason, failures)
                        failures, last_helper = 0, time.time()
                        if action == "stop":
                            notify("FishBot остановлен по решению ИИ-помощника.")
                            break
                        if action == "pause" and not sleep_bot(60, stop_event):
                            break
                    if not sleep_bot(random.uniform(0.6, 1.4), stop_event):
                        break
        finally:
            hotkeys.stop()
            if responder:
                responder.stop()
            stats = stats_snapshot()
            notify(f"FishBot остановлен. Забросов: {stats['casts']}, поклёвок: {stats['bites']}.")
            TEST_MODE = False
            CONTROL_PAUSED.clear()


if __name__ == "__main__":
    try:
        run_bot()
    except RuntimeError as e:
        raise SystemExit(str(e))
