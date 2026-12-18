"""AnsimusAi server launcher (also used by the single-exe build).

Starts, in one process:
  * the data service (schema_matching_service)  on 127.0.0.1:PILOT_PORT      - internal only, never exposed
  * the advisor (cxo_advisor) + the built React UI on HOST:PORT            - the only thing people connect to

Settings (environment variables, or a .env file next to this file):
  PORT / ANSIMUS_UI_PORT   port to listen on                               (default 8001; hosting platforms set PORT)
  ANSIMUS_HOST             address to listen on                            (default 127.0.0.1; use 0.0.0.0 on a server)
  ANSIMUS_BASIC_AUTH       "user:password" every visitor must enter         (REQUIRED when ANSIMUS_HOST is not local)
  ANSIMUS_ALLOW_OPEN=1     allow a public bind with NO login (do not)
  ANSIMUS_DATA_DIR         where databases and uploads live                (default: platform user folder; use a volume)
  GROQ_API_KEY             turns on /ask and chat (optional)
  ANSIMUS_NO_BROWSER=1     do not open a browser
"""
from __future__ import annotations

import base64
import multiprocessing
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
EXE_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _fix_streams() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        else:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def _data_dir() -> Path:
    if os.environ.get("ANSIMUS_DATA_DIR"):
        d = Path(os.environ["ANSIMUS_DATA_DIR"])
    elif os.name == "nt":
        d = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AnsimusAi"
    else:
        d = Path.home() / ".ansimus"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _pick_port(preferred: int, strict: bool = False) -> int:
    if strict:                                                     # a hosting platform tells us which port to use; do not wander
        return preferred
    for p in range(preferred, preferred + 50):
        if _port_free(p):
            return p
    raise RuntimeError(f"No free port found near {preferred}")


def _load_env(data: Path) -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in (data / ".env", EXE_DIR / ".env"):
        if f.is_file():
            load_dotenv(f, override=False)                         # real environment variables win over a .env file


class Gate:
    """ASGI middleware: HTTP Basic login for everything except /health (so a platform health check still works)."""

    def __init__(self, app, credentials: str):
        self.app, self.cred = app, credentials.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope.get("path") != "/health":
            hdr = dict(scope.get("headers") or []).get(b"authorization", b"")
            ok = False
            if hdr[:6].lower() == b"basic ":
                try:
                    ok = secrets.compare_digest(base64.b64decode(hdr[6:].strip()), self.cred)
                except Exception:  # noqa: BLE001
                    ok = False
            if not ok:
                if scope["type"] == "http":
                    await send({"type": "http.response.start", "status": 401,
                                "headers": [(b"www-authenticate", b'Basic realm="AnsimusAi", charset="UTF-8"'), (b"content-type", b"text/plain; charset=utf-8")]})
                    await send({"type": "http.response.body", "body": "Sign in to use AnsimusAi.".encode()})
                return
        await self.app(scope, receive, send)


def _serve(app, host: str, port: int):
    import uvicorn
    return uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, log_level="warning", proxy_headers=True, forwarded_allow_ips="*"))


def _wait_ready(url: str, timeout: float = 180) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return True
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def main() -> int:
    multiprocessing.freeze_support()
    _fix_streams()
    data = _data_dir()
    _load_env(data)

    host = os.environ.get("ANSIMUS_HOST", "127.0.0.1")
    cred = os.environ.get("ANSIMUS_BASIC_AUTH", "").strip()
    public = host not in LOCAL_HOSTS
    if public and not cred and os.environ.get("ANSIMUS_ALLOW_OPEN") != "1":
        print("REFUSING TO START: ANSIMUS_HOST is public but ANSIMUS_BASIC_AUTH is not set.\n"
              "Anyone who finds the address could use the app, change its data and spend your Groq key.\n"
              "Set ANSIMUS_BASIC_AUTH=user:password (or ANSIMUS_ALLOW_OPEN=1 if you really mean it).", file=sys.stderr)
        return 3
    if cred and ":" not in cred:
        print("ANSIMUS_BASIC_AUTH must look like user:password", file=sys.stderr)
        return 3

    platform_port = os.environ.get("PORT")
    ui_port = _pick_port(int(platform_port or os.environ.get("ANSIMUS_UI_PORT", 8001)), strict=bool(platform_port))
    pilot_port = _pick_port(int(os.environ.get("ANSIMUS_PILOT_PORT", 8000)))
    if pilot_port == ui_port:
        pilot_port = _pick_port(ui_port + 1)

    os.environ["ANSIMUS_DATA_DIR"] = str(data)
    os.environ["ANSIMUS_PILOT_URL"] = f"http://127.0.0.1:{pilot_port}"
    os.environ["DATA_DIR"] = str(data / "pilot" / "data")
    os.environ["DB_PATH"] = str(data / "pilot" / "db" / "pipeline_registry.sqlite")
    os.environ.setdefault("LOG_FORMAT", "text")
    os.chdir(data)
    sys.path[:0] = [str(RES / "schema_matching_service"), str(RES / "cxo_advisor")]

    print(f"AnsimusAi | data folder: {data} | listening on {host}:{ui_port} | login {'required' if cred else 'off'}", flush=True)
    print("Loading (first start can take up to a minute)...", flush=True)

    from app.main import app as pilot_app
    import main as cxo
    from fastapi.staticfiles import StaticFiles

    ui_dir = RES / "ui"
    if not (ui_dir / "index.html").is_file():
        print(f"ERROR: UI files missing at {ui_dir}", file=sys.stderr)
        return 2
    cxo.app.router.routes = [r for r in cxo.app.router.routes if getattr(r, "path", None) != "/"]
    cxo.app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")

    pilot = _serve(pilot_app, "127.0.0.1", pilot_port)                    # internal only
    ui = _serve(Gate(cxo.app, cred) if cred else cxo.app, host, ui_port)
    threading.Thread(target=pilot.run, name="pilot", daemon=True).start()

    local = f"http://127.0.0.1:{ui_port}/"
    auth_header = {"Authorization": "Basic " + base64.b64encode(cred.encode()).decode()} if cred else {}

    def _seed() -> None:
        """Load the synthetic Meridian data once the services are up, so the first visitor does not wait."""
        import json
        if not _wait_ready(local + "health") or not _wait_ready(f"http://127.0.0.1:{pilot_port}/health"):
            return
        try:
            req = urllib.request.Request(local + "cxo/bootstrap", data=b"{}", headers={"Content-Type": "application/json", **auth_header}, method="POST")
            with urllib.request.urlopen(req, timeout=300) as r:
                out = json.loads(r.read())
            print("Data:", "loaded" if out.get("seeded") else out.get("reason", "ready"), flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"Data load failed ({e}). The UI will retry when it opens.", flush=True)

    def _open() -> None:
        if _wait_ready(local + "health"):
            print(f"AnsimusAi is ready on port {ui_port}.", flush=True)
            if not public and not os.environ.get("ANSIMUS_NO_BROWSER"):
                webbrowser.open(local)
            if not os.environ.get("GROQ_API_KEY"):
                print("Note: GROQ_API_KEY is not set, so /ask and chat are off. Everything else works.", flush=True)

    threading.Thread(target=_seed, daemon=True).start()
    threading.Thread(target=_open, daemon=True).start()
    try:
        ui.run()
    except KeyboardInterrupt:
        pass
    pilot.should_exit = True
    return 0


if __name__ == "__main__":
    sys.exit(main())
