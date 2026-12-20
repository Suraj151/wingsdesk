"""Find, and install for this user only, the programs WingsDesk needs.

    detect()                -> {"codex": path|None, "claude": path|None, "tmux": path|None}
    install(name, progress) -> absolute path of the working program; raises DepError

Rules:
- Everything installs under the user's home (this checkout's ``.tools`` or the
  vendor's own per-user location). Nothing needs sudo and nothing system-wide
  changes.
- Downloads come only from the official source of each program and are verified
  before use: Codex release archives against the SHA-256 digest GitHub publishes
  for that asset, tmux packages through apt's signed repository metadata, and
  Claude Code through Anthropic's own installer, which verifies its binary.
- A program counts as found only if it actually runs (``--version``/``-V``),
  so a broken wrapper is never reported as installed.
- tmux is not needed on Windows and is omitted there.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from wingsdesk import former_name, paths

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / ".tools"
WINDOWS = os.name == "nt"
NAMES = ("codex", "claude") if WINDOWS else ("codex", "claude", "tmux")
VERSION_ARGS = {"codex": ["--version"], "claude": ["--version"], "tmux": ["-V"]}
CODEX_RELEASE_API = "https://api.github.com/repos/openai/codex/releases/latest"
CLAUDE_INSTALLER = "https://claude.ai/install.sh"
CLAUDE_INSTALLER_WIN = "https://claude.ai/install.ps1"
TIMEOUT = 60

Progress = Callable[[str], None]


class DepError(RuntimeError):
    """Install or detection failed; the message is shown to the user as is."""


# --------------------------------------------------------------------- search
def search_dirs(home: Path | None = None) -> list[Path]:
    """Where to look, in order: our own tools, the usual per-user and package
    manager folders, then the inherited PATH. A desktop shortcut gets a minimal
    PATH, so the explicit folders matter."""
    home = home or Path.home()
    # An installed app doesn't rely on the tools of an earlier folder: the owner may delete it.
    earlier = [] if paths.profile(ROOT) else [home / ".local/share/wingsdesk/.tools/bin",
                                              home / ".local/share" / former_name.NAME / ".tools/bin"]
    dirs = [TOOLS / "bin", *earlier, home / ".local/bin",
            home / ".npm-global/bin", home / ".bun/bin", home / ".claude/local",
            Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin")]
    if WINDOWS:
        for env in ("APPDATA", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                dirs += [Path(base) / "npm", Path(base) / "Programs" / "claude"]
        dirs.append(home / ".local" / "bin")
    dirs += [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    seen, out = set(), []
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _candidates(name: str, home: Path | None = None) -> list[Path]:
    exts = [".exe", ".cmd", ".bat", ""] if WINDOWS else [""]
    found = [d / (name + e) for d in search_dirs(home) for e in exts]
    if name == "codex":
        found += _vscode_codex(home)
    return found


def _vscode_codex(home: Path | None = None) -> list[Path]:
    """The Codex binary bundled with its VS Code extension, newest first."""
    home = home or Path.home()
    exe = "codex.exe" if WINDOWS else "codex"
    hits = []
    for ext_dir in (".vscode/extensions", ".vscode-server/extensions", ".cursor/extensions"):
        hits += (home / ext_dir).glob(f"openai.chatgpt-*/bin/*/{exe}")

    def version(p: Path):
        tail = p.parents[2].name.split("openai.chatgpt-", 1)[-1]
        return tuple(int(x) if x.isdigit() else 0 for x in tail.replace("-", ".").split("."))
    return sorted(hits, key=version, reverse=True)


def codex_extension_flags(command, args):
    """Handle standalone editor binaries and the legacy extension forwarding script."""
    path = Path(command).resolve()
    if "--no-daemon" in args:
        return []
    try:
        extension = any(p.name.startswith("openai.chatgpt-") for p in path.parents)
        if not extension:
            if path.name != "codex" or path.stat().st_size > 8192:
                return []
            if b"openai.chatgpt-" not in path.read_bytes():
                return []
        help_text = subprocess.run([str(path), "--help"], stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=5, check=True).stdout
        if b"--no-daemon" in help_text.split():
            return ["--no-daemon"]
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def works(path: Path, name: str, run=subprocess.run) -> bool:
    """True only if the program starts and answers its version flag."""
    try:
        if not (path.is_file() and os.access(path, os.X_OK)):
            return False
        r = run([str(path), *VERSION_ARGS[name]], capture_output=True, timeout=15,
                stdin=subprocess.DEVNULL)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def find(name: str, *, home: Path | None = None, run=subprocess.run) -> str | None:
    for path in _candidates(name, home):
        if works(path, name, run):
            return str(path.resolve() if path.is_symlink() else path)
    return None


def detect(*, home: Path | None = None, run=subprocess.run) -> dict[str, str | None]:
    return {name: find(name, home=home, run=run) for name in NAMES}


# -------------------------------------------------------------------- helpers
class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects (official installers redirect to their CDN) but never off HTTPS."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise DepError(f"Refusing a redirect to a non-HTTPS address: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url: str, accept: str | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wingsdesk-desktop-installer",
                                               **({"Accept": accept} if accept else {})})
    opener = urllib.request.build_opener(_HttpsOnlyRedirects())  # urllib verifies TLS
    if not url.startswith("https://"):
        raise DepError(f"Refusing a non-HTTPS download: {url}")
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            return r.read()
    except OSError as e:
        raise DepError(f"Download failed ({url}): {e}. Check the network and retry.") from e


def _target() -> str:
    machine = platform.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine)
    if not arch:
        raise DepError(f"Unsupported processor: {machine}")
    if sys.platform.startswith("linux"):
        return f"{arch}-unknown-linux-musl"
    if sys.platform == "darwin":
        return f"{arch}-apple-darwin"
    if WINDOWS:
        return f"{arch}-pc-windows-msvc"
    raise DepError(f"Unsupported system: {sys.platform}")


def _wrapper(name: str, target: Path, env: dict[str, str] | None = None) -> Path:
    """A tiny launcher in .tools/bin that runs ``target``."""
    bindir = TOOLS / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    if WINDOWS:
        path = bindir / f"{name}.cmd"
        sets = "".join(f'set "{k}={v}"\r\n' for k, v in (env or {}).items())
        path.write_text(f"@echo off\r\n{sets}\"{target}\" %*\r\n")
        return path
    path = bindir / name
    exports = "".join(f'export {k}="{v}${{{k}:+:${k}}}"\n' for k, v in (env or {}).items())
    path.write_text(f'#!/bin/sh\n{exports}exec "{target}" "$@"\n')
    path.chmod(0o755)
    return path


def _safe_extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for member in z.namelist():
                if not (dest / member).resolve().is_relative_to(root):
                    raise DepError("Archive contains an unsafe path.")
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dest, filter="data")  # rejects absolute paths, .., links out


# ---------------------------------------------------------------- installers
def install_codex(progress: Progress, fetch=_fetch) -> Path:
    target = _target()
    progress("Looking up the latest Codex release…")
    release = json.loads(fetch(CODEX_RELEASE_API, "application/vnd.github+json"))
    want = (f"codex-{target}.exe.zip",) if WINDOWS else (f"codex-{target}.tar.gz",)
    asset = next((a for a in release.get("assets", []) if a.get("name") in want), None)
    if not asset:
        raise DepError(f"No Codex build for {target} in release {release.get('tag_name', '?')}.")
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise DepError("The Codex release does not publish a checksum; not installing it unverified.")
    progress(f"Downloading Codex {release.get('tag_name', '')}…")
    data = fetch(asset["browser_download_url"])
    if hashlib.sha256(data).hexdigest() != digest.split(":", 1)[1].lower():
        raise DepError("The Codex download failed its checksum; nothing was installed.")
    dest = TOOLS / "codex" / str(release.get("tag_name", "latest")).replace("/", "_")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / asset["name"]
        archive.write_bytes(data)
        progress("Unpacking Codex…")
        _safe_extract(archive, dest)
    binaries = [p for p in dest.rglob("*") if p.is_file() and p.name.startswith("codex")]
    if len(binaries) != 1:
        raise DepError("Unexpected Codex archive layout; nothing was installed.")
    binary = binaries[0]
    if not WINDOWS:
        binary.chmod(0o755)
    return _wrapper("codex", binary)


def install_claude(progress: Progress, fetch=_fetch, run=subprocess.run) -> Path:
    """Anthropic's own per-user installer (it verifies the binary it downloads)."""
    progress("Downloading the official Claude Code installer…")
    with tempfile.TemporaryDirectory() as tmp:
        if WINDOWS:
            script = Path(tmp) / "install.ps1"
            script.write_bytes(fetch(CLAUDE_INSTALLER_WIN))
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        else:
            script = Path(tmp) / "install.sh"
            script.write_bytes(fetch(CLAUDE_INSTALLER))
            cmd = ["bash", str(script)]
        progress("Installing Claude Code for this user…")
        r = run(cmd, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise DepError("The Claude Code installer failed: " + " / ".join(tail))
    path = find("claude", run=run)
    if not path:
        raise DepError("Claude Code installed but could not be started. Open a new terminal and run `claude`.")
    return Path(path)


def install_tmux(progress: Progress, run=subprocess.run) -> Path:
    """Private tmux from the system's own signed apt repository (no sudo)."""
    if WINDOWS:
        raise DepError("tmux is not needed on Windows.")
    if sys.platform == "darwin":
        if shutil.which("brew"):
            progress("Installing tmux with Homebrew…")
            r = run(["brew", "install", "tmux"], capture_output=True, text=True, timeout=900)
            if r.returncode == 0 and find("tmux", run=run):
                return Path(find("tmux", run=run))
        raise DepError("tmux is missing. Install Homebrew from https://brew.sh, then run: brew install tmux")
    if not (shutil.which("apt-get") and shutil.which("dpkg-deb") and shutil.which("apt-cache")):
        raise DepError("tmux is missing. Install it with your package manager, e.g. "
                       "`sudo dnf install tmux` or `sudo pacman -S tmux`, then reopen the app.")
    progress("Downloading tmux from your system's package repository…")
    deps = run(["apt-cache", "depends", "--no-recommends", "--no-suggests", "--no-conflicts",
                "--no-breaks", "--no-replaces", "--no-enhances", "tmux"],
               capture_output=True, text=True, timeout=60)
    if deps.returncode != 0:
        raise DepError("Could not read the tmux package details from apt.")
    pkgs = ["tmux"] + [line.split(":", 1)[1].strip() for line in deps.stdout.splitlines()
                       if line.strip().startswith("Depends:") and "<" not in line]
    pkgs = [p for p in dict.fromkeys(pkgs) if p and not p.startswith("libc")]
    dest = TOOLS / "tmux"
    with tempfile.TemporaryDirectory() as tmp:
        # apt-get download checks each file against the signed repository index.
        r = run(["apt-get", "download", *pkgs], cwd=tmp, capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            raise DepError("apt could not download tmux: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        progress("Unpacking tmux…")
        for deb in sorted(Path(tmp).glob("*.deb")):
            x = run(["dpkg-deb", "-x", str(deb), str(dest)], capture_output=True, text=True, timeout=120)
            if x.returncode != 0:
                raise DepError(f"Could not unpack {deb.name}.")
    binary = dest / "usr/bin/tmux"
    if not binary.is_file():
        raise DepError("tmux package did not contain usr/bin/tmux.")
    libdirs = sorted(str(p) for p in (dest / "usr/lib").glob("*-linux-gnu")) + [str(dest / "usr/lib")]
    return _wrapper("tmux", binary, {"LD_LIBRARY_PATH": os.pathsep.join(libdirs)})


def install(name: str, progress: Progress = lambda s: None) -> str:
    """Install ``name`` for this user and return the absolute path that works."""
    if name not in NAMES:
        raise DepError(f"Unknown or unneeded program: {name}")
    existing = find(name)
    if existing:
        progress(f"{name} is already installed.")
        return existing
    path = {"codex": install_codex, "claude": install_claude, "tmux": install_tmux}[name](progress)
    if not works(Path(path), name):
        raise DepError(f"{name} was installed but does not start. Please report this.")
    progress(f"{name} is ready.")
    return str(path)


if __name__ == "__main__":
    print(json.dumps(detect(), indent=2))
