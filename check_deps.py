"""Проверка всего, что нужно для fishbot.py: Python, Windows, библиотеки, захват звука игры.

Запуск:                python check_deps.py   (или двойной щелчок по check.bat)
Поставить недостающее: python check_deps.py --install
"""
import importlib
import importlib.metadata
import os
import platform
import subprocess
import sys
import time

PROCESS = "Wow.exe"  # тот же процесс, что в fishbot.py

# (имя для import, имя пакета в pip, зачем нужен)
LIBS = [
    ("pyautogui", "pyautogui", "нажимает клавиши и делает скриншоты чата"),
    ("proctap", "proc-tap", "записывает звук только процесса игры"),
    ("numpy", "numpy", "считает громкость звука"),
]

problems = 0


def ok(text):
    print(f"[OK]     {text}")


def bad(text):
    global problems
    problems += 1
    print(f"[ОШИБКА] {text}")


def warn(text):
    print(f"[!]      {text}")


def check_lib(module, package):
    """(True, версия) или (False, текст ошибки)."""
    try:
        importlib.import_module(module)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    try:
        return True, importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return True, "?"


def find_pid(name):
    out = subprocess.run(["tasklist", "/fi", f"imagename eq {name}", "/fo", "csv", "/nh"],
                         capture_output=True, text=True, errors="ignore").stdout
    for line in out.splitlines():
        parts = line.strip().strip('"').split('","')
        if len(parts) > 1 and parts[0].lower() == name.lower():
            return int(parts[1])
    return None


def check_system():
    ver = platform.python_version()
    if sys.version_info >= (3, 8):
        ok(f"Python {ver} ({platform.architecture()[0]})")
    else:
        bad(f"Python {ver}: нужен 3.8 или новее")
    if sys.platform != "win32":
        bad("бот работает только на Windows")
        return
    build = sys.getwindowsversion().build
    # захват звука одного процесса появился в Windows 10 2004 (сборка 19041)
    if build >= 19041:
        ok(f"Windows, сборка {build}")
    else:
        bad(f"Windows, сборка {build}: нужна Windows 10 2004 (19041) или новее")


def check_libs(install):
    missing = []
    for module, package, why in LIBS:
        good, info = check_lib(module, package)
        if good:
            ok(f"{package:<10} {info:<10} - {why}")
        else:
            missing.append((module, package, why, info))
    if missing and install:
        names = [p for _, p, _, _ in missing]
        print("\nУстанавливаю:", ", ".join(names))
        subprocess.call([sys.executable, "-m", "pip", "install", *names])
        importlib.invalidate_caches()
        print()
        still = []
        for module, package, why, _ in missing:
            good, info = check_lib(module, package)
            if good:
                ok(f"{package:<10} {info:<10} - {why}")
            else:
                still.append((module, package, why, info))
        missing = still
    for _, package, why, info in missing:
        bad(f"{package:<10} нет - {why}  ({info})")
    return not missing


def check_ai():
    if os.environ.get("SMARTAPI_API_KEY") or os.environ.get("OPENAI_API_KEY"):
        ok("API-токен задан - ИИ-автоответ доступен")
    else:
        warn("API-токен не задан - будет использоваться резервный текст без ИИ")


def check_capture():
    """Пробуем секунду послушать игру так же, как это делает бот."""
    pid = find_pid(PROCESS)
    if pid is None:
        warn(f"{PROCESS} не запущен - захват звука не проверен (запустите игру и повторите)")
        return
    ok(f"{PROCESS} запущен, PID {pid}")
    try:
        import numpy as np
        from proctap import ProcessAudioCapture
        buf, end = [], time.time() + 1.0
        with ProcessAudioCapture(pid) as tap:
            while (left := end - time.time()) > 0:
                data = tap.read(timeout=left)
                if data:
                    buf.append(data)
    except Exception as e:
        bad(f"захват звука игры не работает: {type(e).__name__}: {e}")
        return
    if not buf:
        warn("захват работает, но игра за секунду не издала ни звука "
             "(включите эффекты в игре, проверьте микшер Windows)")
        return
    vol = float(np.sqrt(np.mean(np.frombuffer(b"".join(buf), dtype=np.float32) ** 2)))
    ok(f"захват звука игры работает, громкость сейчас {vol:.4f}")


if __name__ == "__main__":
    check_system()
    libs_ok = check_libs("--install" in sys.argv)
    if libs_ok and sys.platform == "win32":
        check_ai()
        check_capture()
    print()
    if problems:
        print(f"Итог: проблем - {problems}.")
        if not libs_ok and "--install" not in sys.argv:
            print("Поставить недостающее: python check_deps.py --install")
    else:
        print("Итог: всё готово, можно запускать start.bat")
    sys.exit(1 if problems else 0)
