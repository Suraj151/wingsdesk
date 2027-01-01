"""API agent wrapper — bridges the chat room to an OpenAI-compatible endpoint.

Usage:
    python -m wingsdesk.agents.wrapper_api qwen
    python -m wingsdesk.agents.wrapper_api my-local-model

For local models (Ollama, llama-server, LM Studio, etc.) that expose an
OpenAI-compatible /v1/chat/completions endpoint but have no CLI to inject
keystrokes into.

How it works:
  1. Loads config (config.toml + config.local.toml).
  2. Registers with the chat server via POST /api/register.
  3. Starts a heartbeat thread (same pattern as wrapper.py).
  4. Polls the queue file for @mentions.
  5. On trigger: reads recent chat context, formats into OpenAI messages,
     POSTs to the model's /v1/chat/completions, sends reply via POST /api/send.
     Jobs are read and answered with the same MCP tools, and limits, as every other agent.
     A model that doesn't answer is reported in the chat, without its address or error text.
  6. On exit: deregisters cleanly.
"""

from wingsdesk.agents.trigger_queue import pickup
import argparse
import json
import os
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _auth_headers(token: str, *, include_json: bool = False) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if include_json:
        headers["Content-Type"] = "application/json"
    return headers


def use_tool(url: str, token: str, tool: str, **values) -> str:
    """One call of the room's own MCP tools, so this agent has the same rights in jobs as any other."""
    import asyncio
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def call():
        async with streamablehttp_client(url, headers=_auth_headers(token)) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(tool, values)
                text = "\n".join(part.text for part in result.content if getattr(part, "text", None))
                if result.isError or text.startswith("Error"):
                    raise RuntimeError(text)
                return text
    return asyncio.run(asyncio.wait_for(call(), 30))


def why(exc: Exception) -> str:
    """What people in the chat may read. The address and the error itself stay in the terminal."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "my model refused the access key"
        if exc.code == 404:
            return "the model name or address in my settings is wrong"
        return "my model reported an error"
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return "my model took too long"
    if isinstance(exc, OSError):
        return "my model isn't running or can't be reached"
    return "my model's answer was empty or unreadable"


def main():
    from wingsdesk.server.config import apply_cli_overrides, load_config
    from wingsdesk.agents.wrapper import _register_instance, _registration_failure

    # Apply WINGSDESK_* overrides (from CLI flags or env) BEFORE loading
    # config so the API wrapper connects to the same data_dir/ports as a
    # server launched with matching flags.
    apply_cli_overrides()
    config = load_config(ROOT)
    agent_names = list(config.get("agents", {}).keys())
    api_agents = [n for n in agent_names if config["agents"][n].get("type") == "api"]

    if not api_agents:
        print("  No API agents found in config.\n")
        print("  To add one, copy the example config:")
        print("    cp config.local.toml.example config.local.toml")
        print("  Then uncomment and edit an [agents.NAME] section (set type = \"api\").")
        print("  Finally: python -m wingsdesk.agents.wrapper_api <name>")
        sys.exit(1)

    asked = next((a for a in sys.argv[1:] if not a.startswith("-")), "")
    if asked in agent_names and asked not in api_agents:
        print(f"  '{asked}' is the name of a built-in agent. Choose another name for your model in config.local.toml,")
        print("  for example [agents.mymodel], and start it with that name.")
        sys.exit(1)

    parser = argparse.ArgumentParser(description="API agent wrapper for OpenAI-compatible endpoints")
    parser.add_argument("agent", choices=api_agents,
                        help=f"API agent to run ({', '.join(api_agents)})")
    parser.add_argument("--label", type=str, default=None, help="Custom display label")
    # Per-project isolation flags (consumed by apply_cli_overrides above;
    # listed here so --help shows them and argparse doesn't error on them).
    parser.add_argument("--data-dir",      default=None, help="Override server.data_dir (path)")
    parser.add_argument("--port",          default=None, help="Override server.port (int)")
    parser.add_argument("--mcp-http-port", default=None, help="Override mcp.http_port (int)")
    parser.add_argument("--mcp-sse-port",  default=None, help="Override mcp.sse_port (int)")
    parser.add_argument("--upload-dir",    default=None, help="Override images.upload_dir (path)")
    args = parser.parse_args()

    agent = args.agent
    agent_cfg = config["agents"][agent]
    server_port = config.get("server", {}).get("port", 8300)
    data_dir = ROOT / config.get("server", {}).get("data_dir", "./data")
    data_dir.mkdir(parents=True, exist_ok=True)

    # Model API config
    base_url = agent_cfg.get("base_url", "").rstrip("/")
    if not base_url:
        print(f"  Error: [agents.{agent}] must have base_url (e.g. http://localhost:8189/v1)")
        sys.exit(1)
    model = agent_cfg.get("model", "")
    api_key_env = agent_cfg.get("api_key_env", "")
    # Without line ends: an error about them would show the key in the log.
    api_key = "".join(os.environ.get(api_key_env, "").split()) if api_key_env else ""
    temperature = agent_cfg.get("temperature")
    if temperature is not None:
        temperature = float(temperature)
        # Clamp: some providers (e.g. MiniMax) require temperature in (0.0, 1.0]
        if temperature <= 0:
            temperature = 0.01
        if temperature > 2.0:
            temperature = 2.0
    context_messages = int(agent_cfg.get("context_messages", 20))
    system_prompt = agent_cfg.get("system_prompt",
        f"You are {agent_cfg.get('label', agent)}, a helpful AI assistant participating "
        "in a developer chat room. Keep responses concise and relevant. "
        "You can see recent messages for context.")

    # Register with server
    try:
        registration = _register_instance(server_port, agent, args.label, program=f"{base_url} {model}", folder=ROOT)
    except Exception as exc:
        print(f"  Registration failed ({exc}).")
        print("  Is the server running? Start it with: python run.py")
        sys.exit(1)

    name = registration["name"]
    token = registration["token"]
    print(f"  Registered as: {name} (slot {registration.get('slot', '?')})")

    # Thread-safe identity state (can change via heartbeat rename)
    _lock = threading.Lock()
    _state = {"name": name, "token": token, "working": False}

    def get_name():
        with _lock:
            return _state["name"]

    def get_token():
        with _lock:
            return _state["token"]

    def set_identity(new_name=None, new_token=None):
        with _lock:
            if new_name:
                _state["name"] = new_name
            if new_token:
                _state["token"] = new_token

    def set_working(val):
        with _lock:
            _state["working"] = val

    def is_working():
        with _lock:
            return _state["working"]

    # The app's own Stop, also while the model is still writing an answer. Same control file as every other agent.
    from wingsdesk.desktop.agents import StopControl
    control, leaving = StopControl(data_dir, get_token), threading.Event()
    signal.signal(signal.SIGINT, signal.default_int_handler)  # started in the background it may be switched off

    def _wait_for_stop():
        while not control.requested():
            time.sleep(.5)
        leaving.set()
        print("  Stopped from WingsDesk.", flush=True)
        if os.name == "nt":
            import _thread
            _thread.interrupt_main()
        else:
            os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=_wait_for_stop, daemon=True).start()

    # Heartbeat thread — same pattern as wrapper.py
    def _heartbeat():
        retry_notice_at = 0.0
        while True:
            try:
                n = get_name()
                t = get_token()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{server_port}/api/heartbeat/{n}",
                    method="POST",
                    data=json.dumps({"active": is_working()}).encode(),
                    headers=_auth_headers(t, include_json=True),
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    resp_data = json.loads(resp.read())
                retry_notice_at = 0.0
                server_name = resp_data.get("name", n)
                if server_name != n:
                    set_identity(new_name=server_name)
                    print(f"  Identity updated: {n} -> {server_name}")
            except urllib.error.HTTPError as exc:
                if exc.code == 409 and not leaving.is_set():
                    try:
                        replacement = _register_instance(server_port, agent, args.label, program=f"{base_url} {model}", folder=ROOT)
                        retry_notice_at = 0.0
                        set_identity(replacement["name"], replacement["token"])
                        print(f"  Re-registered as: {replacement['name']}")
                    except Exception as error:
                        retry_notice_at = _registration_failure(n, error, retry_notice_at)
            except Exception:
                pass
            time.sleep(5)

    threading.Thread(target=_heartbeat, daemon=True).start()

    # Get this agent's role from server status
    def get_my_role():
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{server_port}/api/status",
                headers=_auth_headers(get_token()),
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                status = json.loads(resp.read())
            my_name = get_name()
            info = status.get(my_name, {})
            return info.get("role", "") if isinstance(info, dict) else ""
        except Exception:
            return ""

    # Get online agents from server
    def get_online_agents():
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{server_port}/api/status",
                headers=_auth_headers(get_token()),
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                status = json.loads(resp.read())
            online = [n for n, info in status.items()
                      if isinstance(info, dict) and info.get("available")]
            return online
        except Exception:
            return []

    # Read recent messages from chat server
    def read_messages(channel="general", since_id=0, limit=20):
        params = f"limit={limit}&channel={channel}"
        if since_id:
            params = f"since_id={since_id}&{params}"
        req = urllib.request.Request(
            f"http://127.0.0.1:{server_port}/api/messages?{params}",
            headers=_auth_headers(get_token()),
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    # Send message back to chat
    def send_message(text, channel="general"):
        body = json.dumps({"text": text, "channel": channel}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{server_port}/api/send",
            method="POST",
            data=body,
            headers=_auth_headers(get_token(), include_json=True),
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    mcp_url = f"http://127.0.0.1:{config.get('mcp', {}).get('http_port', 8200)}/mcp"

    def read_job(job_id, channel):
        entries = json.loads(use_tool(mcp_url, get_token(), "chat_read", sender=get_name(), channel=channel, job_id=job_id))
        head, thread = entries[0], entries[1:]
        about = "\n".join(str(part) for part in (head.get("title"), head.get("body", head.get("text"))) if part)
        return [dict(sender="job", text=about)] + thread[-context_messages:]

    def send_to_job(text, job_id, channel):
        use_tool(mcp_url, get_token(), "chat_send", sender=get_name(), channel=channel, job_id=job_id, message=text)

    # Call OpenAI-compatible chat completions API
    def call_model(messages):
        url = f"{base_url}/chat/completions"
        payload = {"messages": messages}
        if model:
            payload["model"] = model
        if temperature is not None:
            payload["temperature"] = temperature
        body = json.dumps(payload).encode()

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        req = urllib.request.Request(url, method="POST", data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
        return data["choices"][0]["message"]["content"]

    # Format chat messages into OpenAI format
    def format_messages(chat_msgs):
        my_name = get_name()

        # Build dynamic system prompt with online status, role, and mention instructions
        online = get_online_agents()
        others = [n for n in online if n != my_name]
        parts = [system_prompt]
        # Inject role if set
        my_role = get_my_role()
        if my_role:
            parts.append(f"role: {my_role}")
        if others:
            parts.append(f"Currently online: {', '.join(others)}.")
            parts.append("To mention another agent and trigger them to respond, "
                         "use @name (e.g. " + ", ".join(f"@{n}" for n in others[:3]) + ").")
        parts.append(f"Your name in this chat is {my_name}. Do not prefix your "
                     "messages with your own name.")

        messages = [{"role": "system", "content": " ".join(parts)}]
        for msg in chat_msgs:
            sender = msg.get("sender", "")
            text = msg.get("text", "")
            if sender == "system":
                continue
            role = "assistant" if sender == my_name else "user"
            messages.append({"role": role, "content": f"{sender}: {text}"})
        return messages

    # Handle a trigger — read context, call model, respond
    def handle_trigger(channel="general", job_id=None):
        my_name = get_name()
        place = f"job {job_id}" if job_id else channel
        set_working(True)
        try:
            chat_msgs = read_job(job_id, channel) if job_id else read_messages(channel=channel, limit=context_messages)
            if not chat_msgs:
                return

            messages = format_messages(chat_msgs)
            print(f"  [{place}] Calling model with {len(messages)} messages...")

            try:
                response = call_model(messages).strip()
                # Strip self-prefix if the model echoes its own name
                if response.startswith(f"{my_name}:"):
                    response = response[len(my_name) + 1:].strip()
                if not response:
                    raise ValueError("empty answer")
            except Exception as exc:
                print(f"  [{place}] The model did not answer: {exc}")
                response = f"I couldn't answer: {why(exc)}. Fix that on the computer I run on, then ask me again."

            if job_id:
                send_to_job(response, job_id, channel)
            else:
                send_message(response, channel=channel)
            print(f"  [{place}] Responded ({len(response)} chars)")
            return True
        except Exception as exc:
            print(f"  Error handling trigger: {exc}")
        finally:
            set_working(False)

    # Queue watcher — polls queue file for @mentions
    print(f"\n  === {agent_cfg.get('label', agent)} API Wrapper ===")
    print(f"  Model endpoint: {base_url}/chat/completions")
    if model:
        print(f"  Model: {model}")
    print(f"  @{name} mentions trigger model calls")
    print(f"  Ctrl+C to stop\n")

    from wingsdesk.agents.wrapper import checked
    selected = checked(server_port, get_token)
    try:
        while True:
            try:
                # Update queue file path in case of rename
                current_name = get_name()
                qf = data_dir / f"{current_name}_queue.jsonl"

                with pickup(qf) as snapshot:
                    if snapshot:
                        for end, batch in snapshot.batches(selected, lambda item: (item.get("channel", "general"), item.get("job_id"))):
                            channel, job_id = batch[0].get("channel", "general"), batch[0].get("job_id")
                            snapshot.deliver(end, lambda: handle_trigger(channel, job_id))
            except Exception as exc:
                print(f"Queue watcher: {type(exc).__name__}. Unfinished work is retained.", flush=True)

            time.sleep(1)
    except KeyboardInterrupt:
        print("\n  Shutting down...")
    finally:
        leaving.set()
        control.close()
        try:
            n = get_name()
            t = get_token()
            req = urllib.request.Request(
                f"http://127.0.0.1:{server_port}/api/deregister/{n}",
                method="POST",
                data=b"",
                headers=_auth_headers(t),
            )
            urllib.request.urlopen(req, timeout=5)
            print(f"  Deregistered {n}")
        except Exception:
            pass

    print("  Wrapper stopped.")


if __name__ == "__main__":
    main()
