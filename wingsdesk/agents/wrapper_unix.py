"""Mac/Linux agent injection — pastes the prompt into the agent CLI via tmux.

Called by wrapper.py on Mac and Linux. Requires tmux to be installed.
  - Mac:   brew install tmux
  - Linux: apt install tmux  (or yum, pacman, etc.)

How it works:
  1. Creates a tmux session running the agent CLI
  2. Queue watcher delivers the prompt as one bracketed paste
     ('tmux load-buffer' + 'tmux paste-buffer -p'), then presses Enter
  3. Wrapper attaches to the session so you see the full TUI
  4. Ctrl+B, D to detach (agent keeps running in background)
"""

import contextlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import shutil
import subprocess
import sys
import time
import uuid

TMUX_COMMAND_TIMEOUT = 5.0


def _exact(session_name: str) -> str:
    """A tmux target for this session and no other. A bare name also matches any
    session it is a prefix of, so 'wingsdesk-claude' would otherwise reach
    'wingsdesk-claude-2' whenever the first is gone."""
    return "=" + session_name


def _session_exists(session_name: str) -> bool:
    """Return True while the tmux session is still alive."""
    result = subprocess.run(
        ["tmux", "has-session", "-t", _exact(session_name)],
        capture_output=True,
    )
    return result.returncode == 0


def _check_tmux():
    """Verify tmux is installed, exit with helpful message if not."""
    if shutil.which("tmux"):
        return
    print("\n  Error: tmux is required for auto-trigger on Mac/Linux.")
    if sys.platform == "darwin":
        print("  Install: brew install tmux")
    else:
        print("  Install: apt install tmux  (or yum/pacman equivalent)")
    sys.exit(1)


def _pane_id(tmux_session: str) -> str | None:
    """Resolve the session's active pane once, so paste and Enter hit the same pane."""
    result = subprocess.run(
        ["tmux", "display-message", "-p", "-t", _exact(tmux_session) + ":", "#{pane_id}"],
        capture_output=True, timeout=TMUX_COMMAND_TIMEOUT,
    )
    if result.returncode != 0:
        return None
    pane = result.stdout.decode(errors="replace").strip()
    return pane or None


def _drop_buffer(name: str) -> None:
    subprocess.run(["tmux", "delete-buffer", "-b", name],
                   capture_output=True, timeout=TMUX_COMMAND_TIMEOUT)


# Session names and pane IDs may be reused after an exit or tmux server restart.
_OWNER_FORMAT = "#{pid} #{session_id} #{pane_id} #{pane_pid}"


def _owned_pane(identity):
    if not re.fullmatch(rb"[0-9]+ [$][0-9]+ %[0-9]+ [0-9]+", identity):
        return None
    pane = identity.split()[2].decode("ascii")
    result = subprocess.run(
        ["tmux", "display-message", "-p", "-t", pane, _OWNER_FORMAT],
        capture_output=True, timeout=TMUX_COMMAND_TIMEOUT,
    )
    return pane if result.returncode == 0 and result.stdout.strip() == identity else None


def _ended(identity):
    """Whether the program in this pane is over. tmux keeps the pane and its last screen (remain-on-exit)."""
    result = subprocess.run(["tmux", "display-message", "-p", "-t", identity.split()[2].decode("ascii"),
                             _OWNER_FORMAT + " #{pane_dead}"], capture_output=True, timeout=TMUX_COMMAND_TIMEOUT)
    return result.returncode == 0 and result.stdout.strip() == identity + b" 1"


def _last_screen(pane):
    said = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-S", "-200", "-t", pane], capture_output=True,
                          timeout=TMUX_COMMAND_TIMEOUT).stdout.decode("utf-8", "replace")
    lines = [line.rstrip() for line in said.splitlines() if not line.startswith("Pane is dead")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[-8000:]


def _report_stop(queue_file, agent, screen):
    """The server tells it in the chat, and the Terminals window shows what the agent said last. Only the owner can read it."""
    told = Path(queue_file)
    with contextlib.suppress(OSError):
        if screen is not None:
            part = told.with_name(f".{agent}-last-screen.part")
            part.unlink(missing_ok=True)
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
                json.dump(dict(provider=agent, time=int(time.time()), screen=screen), out)
            part.replace(last_screen_path(told.parent, agent))
        told.with_name(f"{agent}_stopped").write_text(agent.capitalize(), "utf-8")


def last_screen_path(directory, agent):
    return Path(directory) / f"{agent}-last-screen.json"


def inject(text: str, *, tmux_session: str, delay: float = 0.3, identity=None,
           wait_for_input=None) -> bool:
    """Deliver text to the agent CLI as ONE bracketed paste, then press Enter.

    Why a paste and not send-keys: a pty's raw input queue is finite (1024
    bytes on macOS), so a single long `send-keys -l` can reach the CLI as
    several reads. Claude Code treats a large read as a paste and, when typed
    text follows a paste before Enter, submits only the typed text: measured on
    macOS, a 1204-byte prompt arrived as its last 182 characters. With
    `paste-buffer -p`, tmux wraps the text in ESC[200~ / ESC[201~ when the CLI
    has enabled bracketed paste mode, and those delimiters let the CLI
    reassemble one paste across split reads. A CLI that never asked for
    bracketed paste gets the plain bytes, exactly as before.

    Returns True only when tmux accepted both the paste and Enter. On any
    failure, a non-zero exit, timeout or an exception launching tmux, it prints a
    diagnostic, cleans up its buffer on a best-effort basis, sends nothing
    further, and returns False (the queue watcher swallows exceptions, so a
    raise alone would be invisible). Each delivery and cleanup command has a
    time limit so a stuck tmux cannot block the queue watcher indefinitely.
    Failure does not imply that retrying is safe: a paste may have arrived.
    """
    buffer_name = f"wingsdesk-inject-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    try:
        return _deliver(text, tmux_session, buffer_name, delay, identity, wait_for_input)
    except Exception as exc:  # launching tmux itself failed, not a non-zero exit
        print(f"  INJECT FAILED: {type(exc).__name__}: {exc}")
        try:
            _drop_buffer(buffer_name)
        except Exception:
            pass
        return False


def _wait_for_model_choice(identity, stop_requested):
    """Hold the queued mention while Codex shows a menu or asks for permission."""
    from wingsdesk.approvals.requests import LIMIT_NOTICE, visible_request
    while not (stop_requested and stop_requested()):
        pane = _owned_pane(identity)
        if not pane:
            return False
        result = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", pane],
                                capture_output=True, timeout=TMUX_COMMAND_TIMEOUT)
        if result.returncode:
            return False
        from wingsdesk.approvals.codex_live_permissions import menu_open
        screen = result.stdout.decode("utf-8", "replace")
        if not screen.strip():  # still starting: its first question may come next, and a digit in the message would choose
            time.sleep(1)
            continue
        # The usage-limit notice is not a question, so it must not hold the queue.
        # Enter on any other question would answer it for the owner: "Trust and continue" is the first choice.
        asking = visible_request("codex", screen) not in (None, LIMIT_NOTICE)
        # Narrow terminals wrap the footer, so join the last lines.
        footer = " ".join(screen.split()[-16:])
        if not asking and not menu_open(screen) and not re.search(
                r"(?i)\benter to (?:confirm|select|continue|submit)\b.{0,40}\besc\b"
                r"|\besc to cancel$", footer):
            return not (stop_requested and stop_requested())
        time.sleep(1)
    return False


def _wait_for_claude_input(identity, stop_requested):
    """Keep the current queue item in the watcher until the owner clears the menu."""
    from wingsdesk.approvals.requests import visible_request
    while not (stop_requested and stop_requested()):
        pane = _owned_pane(identity)
        if not pane:
            return False
        result = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", pane],
                                capture_output=True, timeout=TMUX_COMMAND_TIMEOUT)
        if result.returncode or not result.stdout.strip():
            return False
        screen = result.stdout.decode("utf-8", "replace").rstrip()
        # Claude also uses confirmation footers for choices outside approvals.
        footer = screen.splitlines()[-1].strip()
        menu = re.search(r"(?i)\benter\s+to\s+(?:select|confirm|continue|submit)\b"
                         r"|\besc to cancel\b", footer)
        if not menu and not visible_request("claude", screen):
            return not (stop_requested and stop_requested())
        time.sleep(1)
    return False


def _screen(pane):
    result = subprocess.run(["tmux", "capture-pane", "-p", "-J", "-t", pane], capture_output=True, timeout=TMUX_COMMAND_TIMEOUT)
    return None if result.returncode else "".join(result.stdout.decode("utf-8", "replace").split())


def working(identity, pause=1):
    """Is the agent in this pane in a turn, or does it ask something in one? It says so, or its screen moves."""
    pane = _owned_pane(identity) if identity else None
    if not pane:
        return False

    def look():
        said = subprocess.run(["tmux", "capture-pane", "-p", "-t", pane], capture_output=True, timeout=TMUX_COMMAND_TIMEOUT).stdout
        return _without_codex_input_animation(said)
    says = re.compile(rb"(?i)esc\s+to\s+(interrupt|cancel)")
    try:
        before = look()
        if says.search(before[-3000:]):
            return True
        time.sleep(pause)
        after = look()
        return after != before or bool(says.search(after[-3000:]))
    except (OSError, subprocess.SubprocessError):
        return True  # not known: whoever wants to stop it tries


def interrupt(identity, tries=3):
    """Stops the turn as a person does it, with Escape. -> True only when the agent is seen to be idle after it."""
    for _ in range(tries):
        pane = _owned_pane(identity) if identity else None
        if not pane or subprocess.run(["tmux", "send-keys", "-t", pane, "Escape"], capture_output=True,
                                      timeout=TMUX_COMMAND_TIMEOUT).returncode:
            return False
        time.sleep(1)
        if not working(identity):
            return True
    return False


def _traces(screen, text):
    """How often the end of the text, or the note a CLI shows for a long paste, is on the screen."""
    if screen is None:
        return None
    return screen.count("".join(text.split())[-24:]) + len(re.findall(r"(?i)\[pasted(?:text|content)", screen))


def _wait_until_shown(pane, text, before, longest):
    """The CLI has the whole text once it shows it. One that doesn't show it gets the full time."""
    end = time.monotonic() + longest
    while time.monotonic() < end:
        time.sleep(.03)
        now = _traces(_screen(pane), text)
        if now is None:
            return  # the pane is gone: the caller looks whose it is before Enter
        if now > before:
            time.sleep(.03)
            return


def _deliver(text: str, tmux_session: str, buffer_name: str, delay: float, identity=None,
             wait_for_input=None) -> bool:
    """The paste-then-Enter sequence; every tmux exit status is checked."""
    pane = _pane_id(tmux_session) if identity is None else _owned_pane(identity)
    if pane is None:
        print(f"  INJECT FAILED: no pane for tmux session {tmux_session!r}")
        return False

    loaded = subprocess.run(
        ["tmux", "load-buffer", "-b", buffer_name, "-"],
        input=text.encode("utf-8"),
        capture_output=True, timeout=TMUX_COMMAND_TIMEOUT,
    )
    if loaded.returncode != 0:
        print(f"  INJECT FAILED: load-buffer exit {loaded.returncode}: "
              f"{loaded.stderr.decode(errors='replace').strip()}")
        _drop_buffer(buffer_name)
        return False

    # -p: bracket the paste if the pane asked for it; -d: drop the buffer after.
    if ((wait_for_input and not wait_for_input())
            or (identity is not None and _owned_pane(identity) != pane)):
        _drop_buffer(buffer_name)
        return False
    before = _traces(_screen(pane), text) if delay <= .3 else None  # a longer delay was set for this agent on purpose
    pasted = subprocess.run(
        ["tmux", "paste-buffer", "-p", "-d", "-b", buffer_name, "-t", pane],
        capture_output=True, timeout=TMUX_COMMAND_TIMEOUT,
    )
    if pasted.returncode != 0:
        print(f"  INJECT FAILED: paste-buffer exit {pasted.returncode}: "
              f"{pasted.stderr.decode(errors='replace').strip()}")
        _drop_buffer(buffer_name)
        return False

    # Scale delay with text length so longer prompts get more processing time
    longest = max(delay, len(text) * 0.001)
    if before is None:
        time.sleep(longest)
    else:
        _wait_until_shown(pane, text, before, longest)
    # The watcher consumes its queue entry before calling inject. Hold here,
    # without ever replaying the paste, if a menu appeared during the delay.
    if wait_for_input and not wait_for_input():
        return False
    if identity is not None and _owned_pane(identity) != pane:
        return False
    entered = subprocess.run(
        ["tmux", "send-keys", "-t", pane, "Enter"],
        capture_output=True, timeout=TMUX_COMMAND_TIMEOUT,
    )
    if entered.returncode != 0:
        print(f"  INJECT FAILED: Enter exit {entered.returncode}: "
              f"{entered.stderr.decode(errors='replace').strip()}")
        return False
    return True


def _without_codex_input_animation(output: bytes) -> bytes:
    """Ignore Codex's single-dot particles in and immediately around its prompt.

    Keep output above the composer intact, including real Braille output and
    progress spinners. Replacing particles with spaces preserves text columns.
    """
    dots = "⠁⠂⠄⠈⠐⠠⡀⢀"
    lines = output.decode("utf-8", errors="replace").splitlines()
    prompt = next((i for i in range(len(lines) - 1, -1, -1)
                   if lines[i].lstrip(" " + dots).startswith("›")), None)
    if prompt is None:
        return output
    translation = str.maketrans({dot: " " for dot in dots})
    lines[prompt] = lines[prompt].translate(translation).rstrip()
    for index in (prompt - 1, prompt + 1):
        if 0 <= index < len(lines) and not lines[index].strip(" \t" + dots):
            lines[index] = ""
    return "\n".join(lines).encode("utf-8")


def get_activity_checker(session_name, trigger_flag=None, *, provider=""):
    """Return a callable that detects tmux pane output by hashing content."""
    last_hash = [None]

    def check():
        check.detail = None
        # External trigger: queue watcher injected a message
        if trigger_flag is not None and trigger_flag[0]:
            trigger_flag[0] = False
            return True
        try:
            result = subprocess.run(
                ["tmux", "capture-pane", "-t", _exact(session_name) + ":", "-p"],
                capture_output=True, timeout=2,
            )
            output = result.stdout
            from wingsdesk.server.channel_activity import terminal_detail
            check.detail = terminal_detail(provider, output[-4000:].decode("utf-8", "replace"))
            if provider == "codex":
                output = _without_codex_input_animation(output)
            h = hash(output)
            changed = last_hash[0] is not None and h != last_hash[0]
            last_hash[0] = h
            return changed
        except Exception:
            return False

    return check


LOG_SIZE = 1_000_000


class _TerminalOutput:
    """stdout/stderr that survive the terminal window closing.

    The window can close while the agent keeps running in tmux (detach, then close). Writes to the
    gone terminal fail with EIO; from then on, output goes to a private log in the room's data folder."""

    def __init__(self, stream, log_path):
        self._stream, self._log_path, self._log, self._size = stream, log_path, None, 0

    def _fallback(self):
        if self._log is None:
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self._log_path, flags, 0o600)
            try:
                info = os.fstat(fd)
                self._size = info.st_size
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or info.st_nlink != 1 or info.st_mode & 0o077):
                    raise PermissionError("Unsafe wrapper log")
                self._log = os.fdopen(fd, "a", buffering=1)
            except BaseException:
                os.close(fd)
                raise
        return self._log

    def write(self, text):
        if self._log is None:
            try:
                return self._stream.write(text)
            except (OSError, ValueError):
                pass
        try:
            log = self._fallback()
            self._size += len(text)
            if self._size > LOG_SIZE:  # the same line every second for weeks must not fill the disk
                log.truncate(0)
                self._size = len(text)
            return log.write(text)
        except OSError:
            return len(text)

    def flush(self):
        try:
            (self._log or self._stream).flush()
        except (OSError, ValueError):
            # A missing or unwritable log must never stop the heartbeat.
            pass

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _survive_terminal_close(queue_file, agent):
    """Keep the wrapper (heartbeat, queue watcher) alive when its terminal window closes.

    Closing the window sends SIGHUP; the agent itself runs in tmux and is unaffected, so the wrapper
    must not exit either, or the agent drops offline from the chat while still running."""
    import signal
    if not queue_file or not sys.stdout.isatty():
        return  # not started in a terminal window (tests, services): nothing to survive
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    log = Path(queue_file).resolve().with_name(f"{agent}-wrapper.log")
    sys.stdout = _TerminalOutput(sys.stdout, log)
    sys.stderr = _TerminalOutput(sys.stderr, log)


def run_agent(
    command,
    extra_args,
    cwd,
    env,
    queue_file,
    agent,
    no_restart,
    start_watcher,
    strip_env=None,
    pid_holder=None,
    session_name=None,
    inject_env=None,
    inject_delay: float = 0.3,
    stop_requested=None,
    background=False,
):
    """Run agent inside a tmux session, inject via tmux send-keys.
    `background`: no window shows it. The app's own Terminals window can, at any time."""
    _check_tmux()
    _survive_terminal_close(queue_file, agent)

    session_name = session_name or f"wingsdesk-{agent}"
    agent_cmd = " ".join(
        [shlex.quote(command)] + [shlex.quote(a) for a in extra_args]
    )

    # Build env(1) prefix for the command INSIDE the tmux session.
    # subprocess.run(env=...) only affects the tmux client binary — the
    # session shell inherits from the tmux server instead.  Use env(1)
    # to set (-u to unset, VAR=val to inject) vars in the actual session.
    env_parts = []
    if strip_env:
        env_parts.extend(f"-u {shlex.quote(v)}" for v in strip_env)
    if inject_env:
        env_parts.extend(
            f"{shlex.quote(k)}={shlex.quote(v)}"
            for k, v in inject_env.items()
        )
    if env_parts:
        agent_cmd = f"env {' '.join(env_parts)} {agent_cmd}"

    # Resolve cwd to absolute path (tmux -c needs it)
    from pathlib import Path
    abs_cwd = str(Path(cwd).resolve())

    # Wire up injection with the tmux session name
    identity = b""
    watching = False

    import threading
    input_lock = threading.Lock()

    def compact():
        from wingsdesk.desktop.compact import compact_pane
        if not input_lock.acquire(blocking=False):
            return "busy"
        try:
            return compact_pane(identity, Path(command).stem.lower())
        finally:
            input_lock.release()

    def deliver(text):
        with input_lock:
            return deliver_locked(text)

    def permissions(mode):
        provider = Path(command).stem.lower()
        if provider == "codex":
            from wingsdesk.approvals.codex_live_permissions import apply_mode
        elif provider == "claude":
            if any(arg.split("=", 1)[0] in ("--allow-dangerously-skip-permissions",
                                             "--dangerously-skip-permissions") for arg in extra_args):
                return "unavailable"
            if mode not in ("manual", "acceptEdits", "plan", "auto"):
                return "unavailable"
            from wingsdesk.approvals.claude_live_permissions import apply_mode
        else:
            return "unavailable"
        if not input_lock.acquire(blocking=False):
            return "busy"
        try:
            return apply_mode(identity, mode)
        finally:
            input_lock.release()

    def change_model(model):
        from wingsdesk.agents.live_model import command as model_command
        from wingsdesk.agents.claude_launch import MODELS
        from wingsdesk.desktop.compact import send_slash
        provider = Path(command).stem.lower()
        line = model_command(provider, model)
        if not line or model not in MODELS:
            return "unavailable"
        if not input_lock.acquire(blocking=False):
            return "busy"
        try:
            return send_slash(identity, provider, line)
        finally:
            input_lock.release()

    if Path(command).stem.lower() == "claude":
        deliver.change_model = change_model
    deliver.managed_pane = lambda: identity
    deliver.working = lambda: working(identity)

    def stop_turn():
        with input_lock:
            return interrupt(identity)
    deliver.interrupt = stop_turn
    deliver.permissions = permissions
    deliver.compact = compact

    def deliver_locked(text):
        target = identity
        if target and Path(command).stem.lower() == "codex":
            # Checked before the paste and again before Enter: Enter on a
            # permission question would answer it for the owner.
            return inject(text, tmux_session=session_name, delay=inject_delay, identity=target,
                          wait_for_input=lambda: _wait_for_model_choice(target, lambda: identity != target))
        if target and Path(command).stem.lower() == "claude":
            def ready():
                # The lifecycle loop owns stop/switch requests. Calling its
                # callback here could consume a request while holding input_lock.
                return _wait_for_claude_input(target, lambda: identity != target)
            return inject(text, tmux_session=session_name, delay=inject_delay,
                          identity=target, wait_for_input=ready)
        return bool(target) and inject(text, tmux_session=session_name,
                                       delay=inject_delay, identity=target)

    print(f"  Using tmux session: {session_name}")
    print(f"  Detach: Ctrl+B, D  (agent keeps running)")
    print(f"  Reattach: tmux attach -t {session_name}\n")

    rapid_exit = False
    screen = None
    while True:
        try:
            started = time.monotonic()
            # Without exec some shells (sh on Ubuntu) stay in front of the agent, and the app can't recognize its terminal.
            launch = "exec " + agent_cmd
            if rapid_exit and not background:
                # Keep the real error visible in the retry pane without logging
                # terminal output or redirecting the CLI's interactive stderr.
                script = ('"$@" || { rc=$?; echo "Launch failed (exit $rc). '
                          'See the error above. Closing in 10 seconds."; sleep 10; exit "$rc"; }')
                launch = "sh -c " + shlex.quote(script) + " agent-retry " + agent_cmd
            # new-session fails atomically on a duplicate. Never remove a
            # session just because its name happens to match our registration.
            result = subprocess.run(
                ["tmux", "new-session", "-d", "-P", "-F", _OWNER_FORMAT, "-s", session_name,
                 *(["-x", "160", "-y", "48"] if background else []),  # until a window shows it, which sets its own size
                 "-c", abs_cwd, launch,
                 # in one go, so that even a program that ends at once leaves its last words
                 *([";", "set-option", "-p", "-t", _exact(session_name) + ":", "remain-on-exit", "on"] if background else [])],
                env=env, stdout=subprocess.PIPE,
            )
            if result.returncode != 0:
                print(f"  Could not create {session_name}. Check tmux ls for an existing agent.")
                break
            identity = result.stdout.strip()
            if identity and _owned_pane(identity):
                if not watching:
                    start_watcher(deliver)
                    watching = True
                attach = ["tmux", "-u", "attach-session", "-t", identity.split()[1].decode("ascii")]
                if background:
                    while pane := _owned_pane(identity):
                        if stop_requested and stop_requested():
                            raise KeyboardInterrupt
                        if _ended(identity):
                            screen = _last_screen(pane)
                            subprocess.run(["tmux", "kill-pane", "-t", pane], capture_output=True)
                            break
                        time.sleep(.5)
                elif not stop_requested:
                    subprocess.run(attach)
                else:
                    with subprocess.Popen(attach) as attached:
                        while attached.poll() is None:
                            if stop_requested():
                                attached.terminate()
                                raise KeyboardInterrupt
                            try:
                                attached.wait(timeout=.5)
                            except subprocess.TimeoutExpired:
                                pass
            else:
                print("  No verified agent pane. Automatic input is disabled.")
            if _session_exists(session_name) and (not identity or _owned_pane(identity)):
                print(f"\n  Detached. {agent.capitalize()} still running in tmux and online in the chat.")
                print("  You can close this window.")
                print(f"  Reattach: tmux attach -t {session_name}")
                while _session_exists(session_name) and (not identity or _owned_pane(identity)):
                    if stop_requested and stop_requested():
                        raise KeyboardInterrupt
                    time.sleep(1)
                break

            identity = b""
            if no_restart or (stop_requested and stop_requested()):
                break

            print(f"\n  {agent.capitalize()} exited.")
            elapsed = time.monotonic() - started
            if rapid_exit and elapsed < 20:  # Includes the 10-second diagnostic hold.
                print("  Two quick exits. Automatic restart stopped. Check the CLI error above.")
                if queue_file:
                    _report_stop(queue_file, agent, screen)
                break
            rapid_exit = elapsed < 10
            print("  Restarting in 3s... (Ctrl+C to quit)")
            for _ in range(6):
                time.sleep(.5)
                if stop_requested and stop_requested():
                    return
        except KeyboardInterrupt:
            # Only stop our own pane, preserving any panes the user added.
            pane = _owned_pane(identity)
            if pane:
                subprocess.run(["tmux", "kill-pane", "-t", pane], capture_output=True)
            break
        finally:
            identity = b""
