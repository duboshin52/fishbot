import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.request import Request, urlopen

from version import APP_VERSION


def version_tuple(version):
    parts = []
    for part in version.lstrip("vV").split("."):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    return tuple(parts + [0] * (4 - len(parts)))


class UpdateManager:
    def __init__(self, repo):
        self.repo = repo.strip()
        base = os.environ.get("FISHBOT_CONFIG_DIR")
        self.directory = (Path(base) if base else Path(os.environ.get("APPDATA", str(Path.home()))) / "FishBot") / "update"

    def request(self, url):
        headers = {"User-Agent": "FishBot-Updater", "Accept": "application/vnd.github+json"}
        if os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
        else:
            try:
                result = subprocess.run(
                    ["git", "credential", "fill"],
                    input="protocol=https\nhost=github.com\n\n",
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                data = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
                if data.get("username") and data.get("password"):
                    credentials = f"{data['username']}:{data['password']}".encode()
                    headers["Authorization"] = "Basic " + base64.b64encode(credentials).decode()
            except (OSError, subprocess.SubprocessError):
                pass
        return urlopen(Request(url, headers=headers), timeout=25)

    def check_latest(self):
        if not self.repo:
            return None
        url = f"https://api.github.com/repos/{self.repo}/releases/latest"
        with self.request(url) as response:
            release = json.load(response)
        version = str(release.get("tag_name", "")).lstrip("vV")
        if not version or version_tuple(version) <= version_tuple(APP_VERSION):
            return None
        for asset in release.get("assets", []):
            if asset.get("name") == "fishbot.exe":
                return {"version": version, "url": asset["browser_download_url"], "name": asset["name"]}
        raise RuntimeError("В релизе нет файла fishbot.exe")

    def download_and_stage(self, release):
        with self.request(release["url"]) as response:
            data = response.read(200 * 1024 * 1024 + 1)
        if len(data) < 1000000 or len(data) > 200 * 1024 * 1024 or not data.startswith(b"MZ"):
            raise RuntimeError("Скачанный файл не похож на корректный fishbot.exe")
        self.directory.mkdir(parents=True, exist_ok=True)
        new_exe = self.directory / "fishbot_new.exe"
        new_exe.write_bytes(data)
        current_exe = Path(sys.executable).resolve()
        batch = self.directory / "install_update.bat"
        batch.write_text(
            "@echo off\r\n"
            ":retry\r\n"
            f'move /Y "{new_exe}" "{current_exe}" >nul 2>&1\r\n'
            "if errorlevel 1 (\r\n"
            "  timeout /t 1 /nobreak >nul\r\n"
            "  goto retry\r\n"
            ")\r\n"
            f'start "" "{current_exe}"\r\n',
            encoding="ascii",
        )
        return batch

    @staticmethod
    def install(batch):
        if not getattr(sys, "frozen", False):
            raise RuntimeError("Установка обновления доступна только в собранном EXE")
        flags = 0x00000008 | 0x08000000
        subprocess.Popen(["cmd.exe", "/c", str(batch)], close_fds=True, creationflags=flags)
