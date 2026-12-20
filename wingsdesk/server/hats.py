"""Agent hats: small SVGs saved in data/hats.json."""

import asyncio
import re as _re
from pathlib import Path

from wingsdesk.server import state
from wingsdesk.server.broadcast import broadcast_hats
from wingsdesk.server.work_store import read_json, write_json


def _hats_path() -> Path:
    data_dir = state.config.get("server", {}).get("data_dir", "./data")
    return Path(data_dir) / "hats.json"


def _load_hats():
    saved = read_json(_hats_path(), "agent hats", lambda hats: isinstance(hats, dict) and all(isinstance(s, str) for s in hats.values()))
    state.agent_hats = {name: svg for name, svg in (saved or {}).items() if not _foreign(svg)}


def _save_hats():
    write_json(_hats_path(), state.agent_hats)


# What a drawing is made of. Anything else has no place in a hat: the page writes it into itself, and a frame, a link
# or a piece of HTML in it would be one of the page's own.
_SHAPES = set("""svg g defs symbol use path rect circle ellipse line polyline polygon text tspan textpath image
    lineargradient radialgradient stop pattern clippath mask marker filter title desc style
    animate animatetransform animatemotion mpath set""".split())


def _foreign(svg: str) -> str:
    """The first tag that is not part of a drawing, or ''."""
    return next((tag for tag in _re.findall(r"</?([^\s/>]+)", svg)
                 if tag.lower() not in _SHAPES and not tag.lower().startswith(("fe", "!--"))), "")


def _sanitize_svg(svg: str) -> str:
    """Strip dangerous content from SVG string. Until nothing is left: what is cut out can join its neighbours into the same again."""
    before = None
    while svg != before:
        before = svg
        svg = _re.sub(r'<script[^>]*>.*?</script>|\bon\w+\s*=|javascript\s*:', '', svg, flags=_re.DOTALL | _re.IGNORECASE)
    return svg


def set_agent_hat(agent: str, svg: str) -> str | None:
    """Validate, sanitize, and store a hat SVG. Returns error string or None."""
    svg = svg.strip()
    if not svg.lower().startswith("<svg"):
        return "Hat must be an SVG element (starts with <svg)."
    if len(svg) > 5120:
        return "Hat SVG too large (max 5KB)."
    svg = _sanitize_svg(svg)
    if tag := _foreign(svg):
        return f"Hat may hold only shapes, text and gradients, not <{tag[:20]}>."
    state.agent_hats[agent.lower()] = svg
    _save_hats()
    if state._event_loop:
        asyncio.run_coroutine_threadsafe(broadcast_hats(), state._event_loop)
    return None


def clear_agent_hat(agent: str):
    """Remove an agent's hat."""
    key = agent.lower()
    if key in state.agent_hats:
        del state.agent_hats[key]
        _save_hats()
        if state._event_loop:
            asyncio.run_coroutine_threadsafe(broadcast_hats(), state._event_loop)
