"""The server's public surface: every route, its guards and parameters, and the middleware order.

After adding or changing a route on purpose, refresh the saved copy and review its diff:
    .tools/desktop-qt/bin/python -B tests/test_route_contract.py --update
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAVED = Path(__file__).with_name("route_contract.json")


def flatten(routes, prefix="", guards=()):
    """Every route in matching order. Newer FastAPI nests an included router; older versions copy it."""
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is None:
            yield route, prefix + route.path, guards
        else:
            context = route.include_context
            yield from flatten(inner.routes, prefix + context.prefix,
                               guards + tuple(d.dependency.__name__ for d in context.dependencies or ()))


def describe(route, path, guards):
    dependant = getattr(route, "dependant", None)
    params = {}
    for kind in ("path", "query", "header", "cookie", "body"):
        for p in getattr(dependant, kind + "_params", ()):
            params[p.name] = f"{kind} {p.field_info.annotation} {p.field_info!r}"
    return {
        "path": path, "kind": type(route).__name__, "name": route.name,
        "methods": sorted(getattr(route, "methods", None) or []),
        "guards": [*guards, *(d.call.__name__ for d in getattr(dependant, "dependencies", ()))],
        "params": params, "status_code": getattr(route, "status_code", None),
    }


def dump():
    """Run in its own process: configure() starts background threads and changes the shared app."""
    sys.path.insert(0, str(ROOT))
    from wingsdesk.server.app import app, configure
    with tempfile.TemporaryDirectory() as data:
        configure({"server": {"data_dir": data, "port": 8300}}, session_token="contract")
        found = list(flatten(app.routes))
        shadowed = []
        for route, path, _ in found:
            sample = re.sub(r"\{[^}]+\}", "1", path)
            for method in getattr(route, "methods", None) or ["WEBSOCKET"]:
                first = next(r for r, _, _ in found if r.path_regex.match(sample)
                             and method in (getattr(r, "methods", None) or ["WEBSOCKET"]))
                if first is not route:
                    shadowed.append(f"{method} {path} is answered by {first.name}")
        return {
            "routes": sorted((describe(*item) for item in found), key=lambda r: (r["path"], r["methods"])),
            "middleware": [m.cls.__name__ for m in app.user_middleware],
            "startup": [f.__qualname__ for f in app.router.on_startup],
            "shutdown": [f.__qualname__ for f in app.router.on_shutdown],
            "shadowed": shadowed,
        }


class RouteContract(unittest.TestCase):
    maxDiff = None

    def test_routes_and_middleware_match_the_saved_contract(self):
        out = subprocess.run([sys.executable, "-B", __file__, "--dump"], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), json.loads(SAVED.read_text("utf-8")))


if __name__ == "__main__":
    if "--dump" in sys.argv:
        print(json.dumps(dump()))
    elif "--update" in sys.argv:
        SAVED.write_text(json.dumps(dump(), indent=1) + "\n", "utf-8")
    else:
        unittest.main()
