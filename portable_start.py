import argparse
from pathlib import Path
import os
import runpy
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'backend'))

import uvicorn


def open_when_ready(url):
    for _ in range(80):
        try:
            with urllib.request.urlopen(url, timeout=1):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.25)


def main(server_mode=False):
    if server_mode:
        server_db = Path(os.environ.get("DB_PATH") or ROOT / "data" / "server.db")
        os.environ["DB_PATH"] = str(server_db.resolve())
    from app.b_engine.studio import InvalidInput, model_from_env
    from app.seed import initialize_server

    os.chdir(ROOT / "backend")
    try:
        model_from_env()
    except InvalidInput as exc:
        raise SystemExit(str(exc)) from exc
    host = os.environ.get('ZHANXUN_HOST', '127.0.0.1') if server_mode else '127.0.0.1'
    port = int(os.environ.get('PORT', '8000')) if server_mode else 8000
    with socket.socket() as listener:
        try:
            listener.bind((host, port))
        except OSError as exc:
            if server_mode:
                raise SystemExit(f'Could not bind {host}:{port}: {exc}') from exc
            listener.bind((host, 0))
        port = listener.getsockname()[1]
        initialize_server()
        url = f"http://{host}:{port}/"
        print(f"Listening at {url}", flush=True)
        worker = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--worker"])
        collector = None
        try:
            os.environ.pop('MIMO_API_KEY', None)
            collector = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--collector"])
            if not server_mode and os.environ.get("ZHANXUN_NO_BROWSER") != "1":
                threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
            server = uvicorn.Server(uvicorn.Config("app.main:app", host=host, port=port))
            server.run(sockets=[listener])
        finally:
            if collector is not None:
                collector.terminate()
                collector.wait()
            if worker.poll() is None:
                worker.terminate()
            worker.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        runpy.run_module("app.worker", run_name="__main__")
    elif sys.argv[1:] == ["--collector"]:
        runpy.run_module("app.collector", run_name="__main__")
    elif sys.argv[1:] == ["--check-mimo"]:
        from app.check_mimo import main as check_connection
        sys.exit(check_connection())
    else:
        parser = argparse.ArgumentParser(description='Run the Zhanxun website, worker and collector.')
        parser.add_argument('--server', action='store_true', help='Use server credentials, host and fixed port; skip the desktop browser.')
        main(server_mode=parser.parse_args().server)
