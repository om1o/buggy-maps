"""Run the local Buggy Maps preview with the included Miami-Dade data."""
import argparse
from contextlib import ExitStack
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit
import webbrowser
from zipfile import ZipFile

from regional_homes import default_db, search

BASE = "1e59168aee46ed867bc988107d922e534384dc50"
ROOT = Path(__file__).resolve().parent
CHECKS = (
    "home-choice", "place-discovery", "property-search", "public-sharing",
    "trip-location", "commute-workspace", "parent-booking", "trip-road-network",
    "school-directory", "buggy-school-links", "agent-schools",
)


class BuggyHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, regional_db, **kwargs):
        self.regional_db = regional_db
        super().__init__(*args, **kwargs)

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != '/api/regional-homes':
            return super().do_GET()
        status = 200
        try:
            result = search(self.regional_db, parse_qs(url.query, keep_blank_values=True, max_num_fields=12))
        except ValueError as error:
            status, result = 400, {'error': str(error)}
        except sqlite3.Error:
            status, result = 503, {'error': 'Regional property data is temporarily unavailable.'}
        payload = json.dumps(result, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(payload)

    def log_request(self, code='-', size='-'):
        if not self.path.startswith('/api/regional-homes'):
            super().log_request(code, size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Authorized Sites Git checkout containing v14")
    parser.add_argument("--check", action="store_true", help="Run the map and regional verification scripts and exit")
    parser.add_argument("--no-browser", action="store_true", help="Print the local URL without opening a tab")
    parser.add_argument("--regional-db", type=Path, default=default_db(), help="Path to the regional property index")
    args = parser.parse_args()

    with ExitStack() as resources:
        app = ROOT
        if args.source:
            app = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="buggy-map-")))
            archive = app / "v14.zip"
            subprocess.run(["git", "-C", str(args.source), "-c", "core.autocrlf=false", "archive", "--format=zip", "-0",
                            "-o", str(archive), BASE, "dist"], check=True)
            with ZipFile(archive) as snapshot:
                snapshot.extractall(app)
            shutil.copytree(ROOT / "dist", app / "dist", dirs_exist_ok=True)
            shutil.copytree(ROOT / "scripts", app / "scripts")
        if not (app / "dist/buggy/data/index.json").is_file():
            parser.error("The school and property snapshot is missing. Restore the dist directory from Git or extract the entire bundle.")
        if args.check:
            for name in CHECKS:
                subprocess.run(["node", f"scripts/verify-{name}.mjs"], cwd=app, check=True)
            subprocess.run([sys.executable, "-B", str(ROOT / "scripts/verify-regional-homes.py")], check=True)
            subprocess.run(["node", str(ROOT / "scripts/verify-regional-supabase.mjs")], check=True)
            subprocess.run(["node", "--test", str(ROOT / "scripts/verify-regional-packed.mjs")], check=True)
            print(f"Passed all {len(CHECKS) + 3} verification scripts.")
            return
        handler = partial(BuggyHandler, directory=str(app / "dist"), regional_db=args.regional_db)
        server = resources.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler))
        url = f"http://127.0.0.1:{server.server_port}/buggy/"
        print(f"Buggy Maps is ready at {url}\nPress Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
