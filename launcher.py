from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

import yaml


APP_ID = "NasdaqKlineScanner"
APP_TITLE = "Nasdaq Kline Scanner"
DEFAULT_PORT = 8501
WINDOW_WIDTH = 1440
WINDOW_HEIGHT = 920


def resource_path(relative_path: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative_path


def user_data_dir() -> Path:
    root = os.getenv("LOCALAPPDATA")
    if root:
        return Path(root) / APP_ID
    return Path.home() / f".{APP_ID}"


def show_message(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, APP_TITLE, 0x40)
    except Exception:
        print(message)


def migrate_user_config(config_path: Path) -> None:
    if not config_path.exists():
        return

    try:
        with config_path.open("r", encoding="utf-8") as handle:
            config = yaml.safe_load(handle) or {}
    except Exception:
        return

    if not isinstance(config, dict):
        return

    universe = config.setdefault("universe", {})
    if not isinstance(universe, dict):
        return

    # Carry the bundled universe defaults into an existing installation.  The
    # user config is intentionally persistent, so changing config.yaml alone
    # would otherwise leave older installs on the previous narrow universe or
    # with Chinese-stock filters disabled.
    bundled_defaults: dict = {}
    bundled_config = resource_path("config.yaml")
    try:
        with bundled_config.open("r", encoding="utf-8") as handle:
            bundled = yaml.safe_load(handle) or {}
        bundled_defaults = bundled.get("universe", {}) if isinstance(bundled, dict) else {}
    except Exception:
        bundled_defaults = {}

    changed = False
    bundled_sources = bundled_defaults.get("sources")
    if universe.get("sources") in (["nasdaq", "dow", "sp500"], ["us_common"]):
        if isinstance(bundled_sources, list) and bundled_sources:
            universe["sources"] = list(bundled_sources)
        else:
            universe["sources"] = ["us_common", "nasdaq", "dow", "sp500"]
        changed = True

    for key in ("exclude_countries", "china_name_keywords"):
        if not universe.get(key) and bundled_defaults.get(key):
            universe[key] = list(bundled_defaults[key])
            changed = True

    if universe.get("min_market_cap") == 20_000_000_000:
        universe["min_market_cap"] = 0
        changed = True

    if not changed:
        return

    with config_path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(config, handle, allow_unicode=True, sort_keys=False)


def ensure_user_files() -> Path:
    data_dir = user_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "output").mkdir(exist_ok=True)

    bundled_config = resource_path("config.yaml")
    user_config = data_dir / "config.yaml"
    if bundled_config.exists() and not user_config.exists():
        shutil.copy2(bundled_config, user_config)
    migrate_user_config(user_config)

    return data_dir


def set_runtime_environment(data_dir: Path) -> None:
    os.environ["NASDAQ_KLINE_CONFIG"] = str(data_dir / "config.yaml")
    os.environ["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    os.environ["STREAMLIT_SERVER_HEADLESS"] = "true"


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def find_free_port() -> int:
    for port in range(DEFAULT_PORT, DEFAULT_PORT + 50):
        if port_is_free(port):
            return port
    raise RuntimeError("No free local port found between 8501 and 8550.")


def server_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}", timeout=1.5) as response:
            return response.status == 200
    except Exception:
        return False


def port_file(data_dir: Path) -> Path:
    return data_dir / "server.json"


def read_existing_port(data_dir: Path) -> int | None:
    path = port_file(data_dir)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        port = int(data.get("port"))
    except Exception:
        return None
    return port if server_ready(port) else None


def write_server_info(data_dir: Path, port: int, process: subprocess.Popen[bytes]) -> None:
    payload = {"port": port, "pid": process.pid, "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    port_file(data_dir).write_text(json.dumps(payload, indent=2), encoding="utf-8")


def terminate_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=8)
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def open_native_window(port: int, owned_process: subprocess.Popen[bytes] | None = None) -> None:
    try:
        import webview
    except Exception as exc:
        show_message(
            "Cannot start the desktop window. The embedded WebView dependency is missing.\n\n"
            f"{exc}"
        )
        terminate_process(owned_process)
        return

    url = f"http://127.0.0.1:{port}"
    window = webview.create_window(
        APP_TITLE,
        url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(1100, 720),
    )

    def on_closed() -> None:
        terminate_process(owned_process)

    window.events.closed += on_closed
    webview.start(debug=False)


def run_streamlit_server(port: int) -> None:
    data_dir = ensure_user_files()
    set_runtime_environment(data_dir)
    os.chdir(data_dir)

    app_path = resource_path("app.py")
    if not app_path.exists():
        show_message(f"Cannot find bundled app.py: {app_path}")
        return

    from streamlit.web import cli as stcli

    sys.argv = [
        "streamlit",
        "run",
        str(app_path),
        f"--server.port={port}",
        "--server.headless=true",
        "--server.fileWatcherType=none",
        "--server.runOnSave=false",
        "--browser.gatherUsageStats=false",
        "--global.developmentMode=false",
    ]
    raise SystemExit(stcli.main())


def launch_desktop_app() -> None:
    data_dir = ensure_user_files()
    set_runtime_environment(data_dir)

    existing_port = read_existing_port(data_dir)
    if existing_port:
        open_native_window(existing_port)
        return

    port = find_free_port()
    command = [sys.executable, "--server", "--port", str(port)]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(command, cwd=data_dir, env=os.environ.copy(), creationflags=creationflags)
    write_server_info(data_dir, port, process)

    deadline = time.time() + 60
    while time.time() < deadline:
        if server_ready(port):
            open_native_window(port, process)
            return
        if process.poll() is not None:
            show_message("The local server exited before it was ready.")
            return
        time.sleep(0.8)

    show_message(f"The local server did not become ready in time. Port: {port}")


def main() -> None:
    if "--server" in sys.argv:
        port = DEFAULT_PORT
        if "--port" in sys.argv:
            index = sys.argv.index("--port")
            if index + 1 < len(sys.argv):
                port = int(sys.argv[index + 1])
        run_streamlit_server(port)
    else:
        launch_desktop_app()


if __name__ == "__main__":
    main()
