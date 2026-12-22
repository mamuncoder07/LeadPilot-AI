"""Start and supervise the two public demo processes."""
import os
import signal
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

API_URL = "http://127.0.0.1:18081"


def commands(port):
    if not 1024 <= port <= 65535 or port in (18081, 18012, 18013, 19099):
        raise ValueError("Use a non-reserved PORT distinct from the internal API port")
    python = [sys.executable, "-m"]
    return (
        python + ["uvicorn", "dashboard.public_api:app", "--host", "127.0.0.1",
                  "--port", "18081", "--no-access-log", "--limit-concurrency", "24"],
        python + ["streamlit", "run", "dashboard/app.py", "--server.address=0.0.0.0",
                  f"--server.port={port}", "--server.headless=true", "--server.fileWatcherType=none",
                  "--server.enableAgentApi=false", "--server.maxMessageSize=1",
                  "--server.maxUploadSize=1", "--server.disconnectedSessionTTL=5",
                  "--browser.gatherUsageStats=false", "--server.enableXsrfProtection=true",
                  "--server.enableCORS=true", "--server.enableStaticServing=false"],
    )


def stop(*_):
    raise SystemExit(0)


def main():
    api, ui = commands(int(os.getenv("PORT", "10000")))
    env = {key: os.environ[key] for key in ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP",
                                           "PYTHONDONTWRITEBYTECODE") if key in os.environ}
    env.update(LEADPILOT_PUBLIC_DEMO="1", DATABASE_URL="sqlite://", GEMINI_API_KEY="",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MALLOC_ARENA_MAX="2")
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    children = []
    try:
        children.append(subprocess.Popen(api, env=env))
        opener = build_opener(ProxyHandler({}))
        deadline = time.monotonic() + 60
        while children[0].poll() is None and time.monotonic() < deadline:
            try:
                with opener.open(API_URL + "/ready", timeout=1) as response:
                    if response.read(128) == b'{"public_demo":true}':
                        break
            except URLError:
                time.sleep(0.25)
        else:
            raise SystemExit("Internal demo API did not start")
        children.append(subprocess.Popen(ui, env=env))
        while all(child.poll() is None for child in children):
            time.sleep(0.5)
        raise SystemExit("A demo process stopped")
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    main()
