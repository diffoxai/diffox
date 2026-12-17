"""Writes `js_globals.txt`: the names a JavaScript file can use without defining them, read from the runtimes.

Each name is a property the runtime's global object really has, read off that object and its prototypes up to,
not including, `Object.prototype` (whose `toString` or `hasOwnProperty` a suggestion has no business calling bare).
`constructor`, which every prototype carries, is left out for the same reason. Six readings are joined:

- the language alone: a fresh V8 context, which holds ECMAScript's globals and nothing else (Node's `vm`);
- a Node process;
- the five names CommonJS wraps every module in, read from Node's own wrapper;
- a browser window, a dedicated worker and a service worker, read from headless Chrome.

Only names that are identifiers are kept. Run it where Node and Chrome are installed:
`python -m diffox.fix.js_globals_build [--node PATH] [--chrome PATH] [--out PATH]`.
"""
from __future__ import annotations

import argparse
import datetime
import http.server
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading

_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

#: The global object's own names and its prototypes', in the realm the function runs in.
_OWN = ("function (o) { var out = []; for (var p = o; p && p !== Object.prototype; p = Object.getPrototypeOf(p))"
        " { out.push.apply(out, Object.getOwnPropertyNames(p)); } return out; }")

_NODE = f"""
const vm = require("vm");
const own = {_OWN};
const wrapper = require("module").wrapper[0];
const params = wrapper.slice(wrapper.indexOf("(", 1) + 1, wrapper.indexOf(")")).split(",").map(s => s.trim());
process.stdout.write(JSON.stringify({{
  language: vm.runInNewContext("(" + {json.dumps(_OWN)} + ")(globalThis)"),
  node: own(globalThis),
  commonjs: params,
  version: process.version,
}}));
"""

_PAGE = f"""<!doctype html><meta charset="utf-8"><title>globals</title><script>
(function () {{
  var own = {_OWN};
  var send = function (kind, names) {{ return fetch("/report/" + kind, {{method: "POST", body: JSON.stringify(names)}}); }};
  send("window", own(window)).then(function () {{
    new Worker("/worker.js");
    return navigator.serviceWorker.register("/sw.js");
  }});
}})();
</script>"""

_WORKER = f"""(function () {{
  var own = {_OWN};
  fetch("/report/worker", {{method: "POST", body: JSON.stringify(own(self))}});
}})();"""

_SERVICE_WORKER = f"""(function () {{
  var own = {_OWN};
  var names = own(self);
  self.addEventListener("install", function (event) {{
    event.waitUntil(fetch("/report/serviceworker", {{method: "POST", body: JSON.stringify(names)}}));
  }});
}})();"""

_KINDS = ("window", "worker", "serviceworker")


def read_node(node: str) -> dict:
    """The language's, Node's and CommonJS's names, and Node's version."""
    with tempfile.TemporaryDirectory() as tmp:
        script = pathlib.Path(tmp, "read.cjs")
        script.write_text(_NODE, encoding="utf-8")
        out = subprocess.run([node, str(script)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(out.stdout)


def read_chrome(chrome: str, timeout: float = 60.0) -> dict:
    """The window's, a dedicated worker's and a service worker's names, from headless Chrome on a fresh profile."""
    reports: dict = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the stdlib's name
            body = {"/": (_PAGE, "text/html"), "/worker.js": (_WORKER, "text/javascript"),
                    "/sw.js": (_SERVICE_WORKER, "text/javascript")}.get(self.path)
            if body is None:
                self.send_error(404)
                return
            data = body[0].encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", f"{body[1]}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):  # noqa: N802 - the stdlib's name
            kind = self.path.removeprefix("/report/")
            length = int(self.headers.get("Content-Length") or 0)
            if kind in _KINDS:
                reports[kind] = json.loads(self.rfile.read(length))
                reports.setdefault("agent", self.headers.get("User-Agent", ""))
            self.send_response(204)
            self.end_headers()
            if all(k in reports for k in _KINDS):
                done.set()

        def log_message(self, *args):  # silent
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp()
    browser = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--mute-audio", "--no-first-run", "--no-default-browser-check",
         "--disable-extensions", f"--user-data-dir={profile}", f"http://127.0.0.1:{server.server_port}/"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not done.wait(timeout):
            missing = [k for k in _KINDS if k not in reports]
            raise RuntimeError(f"Chrome did not report {missing} within {timeout:.0f} s")
    finally:
        browser.terminate()
        browser.wait(timeout=20)
        server.shutdown()
        shutil.rmtree(profile, ignore_errors=True)
    return reports


def names(readings: "list[list[str]]") -> "list[str]":
    """The union, identifiers only, `constructor` left out, in code-point order."""
    return sorted({n for reading in readings for n in reading if _IDENTIFIER.fullmatch(n) and n != "constructor"})


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--node", default=shutil.which("node") or "node")
    parser.add_argument("--chrome", default=shutil.which("google-chrome") or _CHROME)
    parser.add_argument("--out", default=str(pathlib.Path(__file__).with_name("js_globals.txt")))
    args = parser.parse_args(argv)
    node, chrome = read_node(args.node), read_chrome(args.chrome)
    version = re.search(r"Chrome/(\d+)", chrome["agent"])
    listed = names([node["language"], node["node"], node["commonjs"], *(chrome[k] for k in _KINDS)])
    header = [
        "# The standard JavaScript globals a suggestion may use without defining, one name a line. Read off the",
        f"# runtimes on {datetime.date.today().isoformat()}: a bare V8 context, Node {node['version']} and its CommonJS "
        f"wrapper, and Chrome {version.group(1) if version else '?'}'s",
        "# window, dedicated worker and service worker. Written by `python -m diffox.fix.js_globals_build`; regenerate",
        "# with it rather than editing by hand (`fix/names.py` reads this file at import).",
    ]
    pathlib.Path(args.out).write_text("\n".join(header + listed) + "\n", encoding="utf-8")
    print(f"{len(listed)} names -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
