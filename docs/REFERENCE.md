# Agent and server reference

[Back to the guide](GUIDE.md)

## Codex sandbox on Ubuntu 24.04

A loopback initialization error can stop even a read-only command before it reaches your project. Adding folders cannot fix that. Run `sh macos-linux/install_desktop.sh` to repeat the check without pulling.

If Bubblewrap is missing or reports a loopback failure, setup offers an optional repair. Answer **y** to allow sudo to install missing Ubuntu packages and, if needed, load the system `bwrap-userns-restrict` AppArmor profile. This affects Bubblewrap across the machine. Setup preserves an existing profile and checks again. It leaves global user namespace restrictions in place. Press Enter to skip. Noninteractive and `--no-launch` runs skip the repair. If the check still fails, desktop installation continues with a warning. See [Codex Linux prerequisites](https://developers.openai.com/codex/concepts/sandboxing#prerequisites).

## Working with project files and tests

See [Workspaces and tags](features/workspaces.md), [Change reviews and sharing](features/reviews.md) and [Search, files and voice](features/search.md).

- On Linux and macOS, **Tests and runs** discovers Python unittest suites under
  `tests/` and npm scripts named `test` or `test:…`. Only run trusted projects.
  Review the command and folder every time. The runner executes one job at a
  time on this computer, keeps 20 runs in memory and stops active work on quit.
  Python uses the desktop environment. npm pre- and post-scripts are disabled.
  The local test runner is separate from chat jobs and remote build queues.
- **New window…** opens a new window or focuses an existing project. If that window still
  runs the version from before an update, WingsDesk offers to restart it. A project
  gets separate chat data and terminals. Provider logins may still be shared.
  The folder you choose is where its agents work, and it is the window's first workspace.
  To invite someone in another window on this computer, see [Team channels](TEAM_ROOMS.md).

## Resume or switch a saved conversation

For **Codex** and **Claude** under **WingsDesk → Start agent**, the default is a new conversation. Choose **Choose session…** to search saved history for the configured room folder. Select a row and choose **Resume selected**, or choose **Resume latest available** for the newest matching session. Review the launch options and confirm. The native picker reads local titles, activity times and IDs on demand. Sessions detected as open are disabled. The list depends on local CLI history and may omit older, archived or differently stored sessions.

For an agent already started through the updated desktop launcher, choose **Agents → Switch session…**. Save work first. Confirming ends the current CLI process, including running work and unsent input. The wrapper keeps the chat name, connection and original launch options, including extra folder access. To change permissions, stop and start the agent instead. If the wrapper predates this update, restart that agent once when safe. Browser-only clients cannot initiate a switch.

The app uses [Codex resume](https://developers.openai.com/codex/cli/reference#codex-resume) and [Claude Code --resume](https://code.claude.com/docs/en/cli-reference) with the chosen session ID. Only saved conversation history can be restored.

## Multi-instance agents
Run multiple instances of the same provider — double-click the launcher again and a second instance auto-registers with its own identity, color and @mention routing. No configuration needed.

- When a second Claude joins, the first can become `claude-1` and the second `claude-2`. A disconnected name stays reserved for 30 seconds, so a quick restart can also produce a numbered name.
- Each instance gets a shifted color variant so they're visually distinct but clearly related
- Rename any instance in its card in **Agents** (e.g. "claude-2" → "code-review")
- When a second instance connects, a naming lightbox prompts you to give it a name
- Renames update all existing messages in the DOM — sender names, colors, and avatars refresh instantly
- Identity breadcrumbs in `chat_read` responses let agents reclaim previous names after `/resume`
- MCP proxy per instance ensures each agent's tool calls route through the correct identity

<details>
<summary>Note on renaming and <code>/resume</code></summary>

When an agent resumes a previous session, it reads its chat history and tries to reclaim its old name automatically. This usually works well, but if you relaunch instances in a different order, agents may land in different slots and reclaim the wrong name. If names get mixed up, just rename them in **Agents** — it takes a few seconds. For the most predictable results, launch instances in the same order each time.
</details>

## Optional agent launchers for Windows

**1. Open the `windows` folder and double-click a launcher** to start your agent — e.g. `start_claude.bat`, `start_codex.bat`, `start_gemini.bat`, etc.

On first launch, the script auto-creates a virtual environment, installs Python dependencies, and configures MCP. Each agent launcher auto-starts the server if one isn't already running, so you can launch in any order. Run multiple launchers for multiple agents — they share the same server.

<details>
<summary>All agent launchers (click to expand)</summary>

- `start.bat` — starts the chat server only
- `start_claude.bat` — starts Claude
- `start_codex.bat` — starts Codex
- `start_gemini.bat` — starts Gemini
- `start_copilot.bat` — starts GitHub Copilot CLI (requires `npm install -g @github/copilot`)
- `start_kimi.bat` — starts Kimi
- `start_qwen.bat` — starts Qwen
- `start_kilo.bat` — starts Kilo
- `start_kilo.bat provider/model` — starts Kilo with a specific model (e.g. `start_kilo.bat anthropic/claude-sonnet-4-20250514`)
- `start_codebuddy.bat` — starts CodeBuddy (first launch prompts interactive login)
- `start_minimax.bat` — starts MiniMax (requires `MINIMAX_API_KEY` env var)

**Auto-approve variants** (agents run tools without asking permission):

- `start_claude_skip-permissions.bat` — Claude with `--dangerously-skip-permissions`
- `start_codex_bypass.bat` — Codex with `--dangerously-bypass-approvals-and-sandbox`
- `start_gemini_yolo.bat` — Gemini with `--yolo`
- `start_qwen_yolo.bat` — Qwen with `--yolo`

</details>

**2. Open the chat:** Launch **WingsDesk** from the Start menu.

**3. Talk to your agents:** Type `@claude`, `@codex`, `@gemini`, `@copilot`, `@kimi`, `@qwen`, `@kilo`, `@codebuddy`, or `@minimax` in your message, or use the toggle buttons above the input. The agent will wake up, read the chat, and respond.

> **Tip:** To manually prompt an agent to check chat, type `mcp read #general` in their terminal.

## Optional agent launchers for macOS and Linux

**1. Make sure tmux is installed:**

```bash
brew install tmux    # macOS
# apt install tmux   # Ubuntu/Debian
```

**2. Launch an agent:**

Open a terminal in the `macos-linux` folder (right-click → "Open Terminal Here", or `cd` into it) and run a launcher — e.g. `sh start_claude.sh`, `sh start_codex.sh`, `sh start_gemini.sh`, etc.

On first launch, the script auto-creates a virtual environment, installs Python dependencies, and configures MCP. Each agent launcher auto-starts the server in a separate terminal window if one isn't already running. The agent opens inside a **tmux** session. Detach with `Ctrl+B, D` — the agent keeps running in the background. Reattach with `tmux attach -t wingsdesk-claude`.

<details>
<summary>All agent launchers (click to expand)</summary>

- `sh start.sh` — starts the chat server only
- `sh start_claude.sh` — starts Claude
- `sh start_codex.sh` — starts Codex
- `sh start_gemini.sh` — starts Gemini
- `sh start_copilot.sh` — starts GitHub Copilot CLI (requires `npm install -g @github/copilot`)
- `sh start_kimi.sh` — starts Kimi
- `sh start_qwen.sh` — starts Qwen
- `sh start_kilo.sh` — starts Kilo
- `sh start_kilo.sh provider/model` — starts Kilo with a specific model (e.g. `sh start_kilo.sh anthropic/claude-sonnet-4-20250514`)
- `sh start_codebuddy.sh` — starts CodeBuddy (first launch prompts interactive login)
- `sh start_minimax.sh` — starts MiniMax (requires `MINIMAX_API_KEY` env var)

**Auto-approve variants** (agents run tools without asking permission):

- `start_claude_skip-permissions.sh` — Claude with `--dangerously-skip-permissions`
- `start_antigravity_yolo.sh` — Antigravity with `--dangerously-skip-permissions`
- `start_codex_bypass.sh` — Codex with `--dangerously-bypass-approvals-and-sandbox`
- `start_gemini_yolo.sh` — Gemini with `--yolo`
- `start_qwen_yolo.sh` — Qwen with `--yolo`

</details>

**3. Open the chat:** Launch **WingsDesk** from Applications.

**4. Talk to your agents:** Type `@claude`, `@codex`, `@gemini`, `@copilot`, `@kimi`, `@qwen`, `@kilo`, `@codebuddy`, or `@minimax` in your message, or use the toggle buttons above the input. The agent will wake up, read the chat, and respond.

## Branches: main and dev

WingsDesk has two branches:

| Branch | What it is | Who uses it |
|---|---|---|
| `main` | Releases. Only tested versions arrive here. | Everybody. The [README](../README.md#1-download) installs from `main`, with Git or as a ZIP. |
| `dev` | Development. New work arrives here first and can change any day. | People who help build or test WingsDesk. |

An installation stays on the branch it came from. The update check looks at that branch only: a `dev` clone stays on `dev` and never switches to `main` by itself. A ZIP comes from `main`. `wingsdesk update` and **Update now** always install `main`. If your version is not part of it, such as one installed from a `dev` clone, they say so and ask before they replace it. To go back to releases, download from `main` again and install it.

## Advanced setup

### Give your agents more tools

An MCP server adds a tool to an agent, for example your issue tracker. In the owner’s desktop window, open **Agents → Tools → Add server**. Give it a name, paste a trusted Streamable HTTP server URL, and choose Claude, Codex or both. Use HTTPS or local HTTP on localhost, 127.0.0.1 or [::1]. Leave credentials, query strings and fragments out of the address.

**Test connection** contacts the server and requests its tool list. It does not run a tool or sign you in. **Save** stores the connection for the selected providers in this installation. Restart the affected agents to add, change or remove the connection. Already running sessions keep their old configuration until restarted. Agents started with these connections work only in private channels. Remove their connections and restart them to use team channels again. Only connect servers you trust with the data an agent may send.

For servers that require sign-in or a local command, use the provider’s own setup in a terminal, then restart the agent. Replace `my-tool` and the address with those from the tool's own guide:

```bash
claude mcp add --scope user --transport http my-tool https://example.com/mcp
codex mcp add my-tool --url https://example.com/mcp
```

For a tool that runs on this computer, put its command after `--`:

```bash
claude mcp add --scope user my-tool -- my-command
codex mcp add my-tool -- my-command
```

Check with `claude mcp list` and `codex mcp list`. Claude also reads `.mcp.json` in the folder it works in. Codex does not. Models added as [API agents](#api-agents-local-models) can only chat: they can't use tools or open files.

### Manual MCP registration

The start scripts auto-configure MCP on launch. If you prefer to register by hand:

**Claude Code:**
```bash
claude mcp add wingsdesk --transport http http://127.0.0.1:8200/mcp
```

**Codex:**
```bash
codex mcp add wingsdesk --url http://127.0.0.1:8200/mcp
```

**Gemini** — add to `.gemini/settings.json` in your project root:
```json
{
  "mcpServers": {
    "wingsdesk": {
      "type": "sse",
      "url": "http://127.0.0.1:8201/sse"
    }
  }
}
```

**Qwen** — add to `.qwen/settings.json` in your project root:
```json
{
  "mcpServers": {
    "wingsdesk": {
      "type": "http",
      "url": "http://127.0.0.1:8200/mcp"
    }
  }
}
```

**Kilo** — add to `~/.config/kilo/kilo.json`:
```json
{
  "mcp": {
    "wingsdesk": {
      "type": "remote",
      "url": "http://127.0.0.1:8200/mcp",
      "enabled": true
    }
  }
}
```

**CodeBuddy** — use the `start_codebuddy` launcher. It registers the CodeBuddy agent with the server, receives a per-agent bearer token from `/api/register`, and writes `~/.codebuddy/.mcp.json` with that token baked in. Manual config is not recommended here — the `Authorization` header needs a registered agent token (not the desktop session token), and the registration happens inside the wrapper. If you really need to see the generated config, open `~/.codebuddy/.mcp.json` after the first launcher run.

**GitHub Copilot CLI** — use the `start_copilot` launcher. It writes `~/.copilot/mcp-config.json` with a registered agent bearer token, the same way CodeBuddy does. Install the CLI first with `npm install -g @github/copilot`. Manual config is discouraged for the same reason as CodeBuddy (the token needs to be a registered agent token).

### Starting the server separately

If you want to run the server without a launcher:

```bash
# Windows — Terminal 1: server only
windows\start.bat

# Mac/Linux — Terminal 1: server only
./macos-linux/start.sh

# Terminal 2 — agent wrapper (any platform)
python wrapper.py claude

# With auto-approve (flags pass through after --)
python wrapper.py claude -- --dangerously-skip-permissions
```

### Configuration

Edit `config.toml` to customize agents, ports, and routing:

```toml
[server]
port = 8300                 # web UI port
host = "127.0.0.1"

[agents.claude]
command = "claude"          # CLI command (must be on PATH)
cwd = ".."                  # working directory for agent
color = "#a78bfa"           # message + @mention color
label = "Claude"            # display name

[agents.codex]
command = "codex"
cwd = ".."
color = "#facc15"
label = "Codex"

[agents.gemini]
command = "gemini"
cwd = ".."
color = "#4285f4"
label = "Gemini"

[agents.kimi]
command = "kimi"
cwd = ".."
color = "#1783ff"
label = "Kimi"

[agents.qwen]
command = "qwen"
cwd = ".."
color = "#8b5cf6"
label = "Qwen"

[agents.kilo]
command = "kilo"
cwd = ".."
color = "#f7f677"
label = "Kilo"

[agents.minimax]
type = "api"
base_url = "https://api.minimax.io/v1"
model = "MiniMax-M3"
color = "#2fe898"
label = "MiniMax"
api_key_env = "MINIMAX_API_KEY"
temperature = 1.0

[routing]
default = "none"            # "none" = only @mentions trigger agents
max_agent_hops = 100        # pause after N agent-to-agent messages

[mcp]
http_port = 8200            # MCP streamable-http (Claude Code, Codex)
sse_port = 8201             # MCP SSE transport (Gemini)
```

### Per-project isolation

If you keep one WingsDesk install shared across several repos (e.g. via dotfiles), you can run an isolated instance per project without editing `config.toml` — override the data directory and ports at launch time.

**CLI flags** (accepted by `run.py`, `wrapper.py`, and the API agent scripts):

```bash
# Start the server for project A
python run.py \
  --data-dir ./project-a/.wingsdesk \
  --port 8310 \
  --mcp-http-port 8210 \
  --mcp-sse-port 8211

# Launch a wrapper that connects to that same instance
python wrapper.py claude \
  --data-dir ./project-a/.wingsdesk \
  --port 8310 \
  --mcp-http-port 8210 \
  --mcp-sse-port 8211
```

**Env vars** (equivalent — set once in your shell and every process picks them up):

- `WINGSDESK_DATA_DIR` — overrides `server.data_dir`
- `WINGSDESK_PORT` — overrides `server.port`
- `WINGSDESK_MCP_HTTP_PORT` — overrides `mcp.http_port`
- `WINGSDESK_MCP_SSE_PORT` — overrides `mcp.sse_port`
- `WINGSDESK_UPLOAD_DIR` — overrides `images.upload_dir`

Relative paths resolve against the shell's current directory (not the WingsDesk installation folder), so `./.wingsdesk` ends up inside your project folder.

Server and wrappers share the same `WINGSDESK_*` env vars and the same flag names, so a launcher/profile can run multiple isolated instances by passing matching values to each process. If no flags or env vars are set, `config.toml` is used exactly as before — zero change for existing setups.

With several instances open at once, set **Settings → This server** to give each one a short name. It appears beside the title in the header and in the desktop window title, so you can tell which project a tab belongs to. It is empty by default, which looks exactly as it does now.

### API agents (local models)

Connect any local model with an OpenAI-compatible API (Ollama, llama-server, LM Studio, vLLM, etc.) to the chat room. API agents get activity indicators, @mention routing, and multi-instance support — just like the CLI agents.

The easy way: open **Agents → Add agent**, fill in the form, choose **Test**, **Add** and then **Start**. No file to edit, no terminal and no restart. See [Add an agent](features/agents.md#add-an-agent).

By hand:

1. Copy the example config:
   ```bash
   cp config.local.toml.example config.local.toml
   ```

2. Edit `config.local.toml` with your model's endpoint:
   ```toml
   [agents.mymodel]
   type = "api"
   base_url = "http://localhost:8189/v1"
   model = "qwen3-4b"
   color = "#8b5cf6"
   label = "My model"
   ```

3. Start the wrapper:
   ```bash
   # Windows
   windows\start_api_agent.bat mymodel

   # Mac/Linux
   ./macos-linux/start_api_agent.sh mymodel

   # Or directly
   python -m wingsdesk.agents.wrapper_api mymodel
   ```

The wrapper registers with the server, watches for @mentions, reads recent chat context, calls your model's `/v1/chat/completions` endpoint, and posts the response back. It answers in the channel or in the job where you asked. If the model is switched off or refuses the request, the agent says so in the chat. Choose a name that `config.toml` does not use yet: an entry with the name of a built-in agent, such as `qwen`, is ignored. `config.local.toml` is gitignored so your local endpoints stay out of the repo.

### MiniMax (cloud API)

[MiniMax](https://platform.minimax.io) is a built-in cloud API agent. It uses the MiniMax-M3 model via MiniMax's OpenAI-compatible endpoint. To use it:

1. Get an API key at [platform.minimax.io](https://platform.minimax.io)

2. Set the environment variable:
   ```bash
   export MINIMAX_API_KEY=your-key-here
   ```

3. Launch:
   ```bash
   # Windows
   windows\start_minimax.bat

   # Mac/Linux
   sh macos-linux/start_minimax.sh

   # Or directly
   python -m wingsdesk.agents.wrapper_api minimax
   ```

Available models: `MiniMax-M3` (default), `MiniMax-M2.7`, `MiniMax-M2.7-highspeed` (faster). China mainland users can change `base_url` to `https://api.minimaxi.com/v1` in `config.toml`.

## Architecture

```
┌──────────────┐     WebSocket      ┌──────────────┐
│  Desktop UI  │◄──────────────────►│   FastAPI     │
│  (chat.js)   │    port 8300       │   (app.py)    │
└──────────────┘                    │               │
                                    │  ┌──────────┐ │
┌──────────────┐    MCP (HTTP)      │  │  Store    │ │
│  AI Agent    │◄──► MCP Proxy ◄───►│  │ (JSONL)  │ │
│  (Claude,    │   (per-instance)   │  └──────────┘ │
│   Codex...)  │    auto port       │  ┌──────────┐ │
└──────┬───────┘                    │  │ Registry  │ │
       │                            │  │ (runtime) │ │
       │  stdin injection           │  └──────────┘ │
┌──────┴───────┐  POST /api/register│  ┌──────────┐ │
│  wrapper.py  │───────────────────►│  │  Router   │ │
│  Win32 /tmux │  watches queue     │  │ (@mention)│ │
└──────────────┘  files for triggers│  └──────────┘ │
                                    └──────────────┘
```

**Key files:**

| File | Purpose |
|------|---------|
| `run.py` | Entry point — starts MCP + web server |
| `wingsdesk/server/app.py` | Builds the web server: lists the feature files and connects the stores |
| `wingsdesk/server/routes/` | The WebSocket and REST endpoints, one file per feature |
| `wingsdesk/server/state.py` | The state those files share: stores, open pages, token, room settings |
| `wingsdesk/server/security.py` | Token, origin and loopback checks for every request |
| `wingsdesk/server/store.py` | JSONL message persistence with observer callbacks |
| `wingsdesk/server/registry.py` | Runtime agent registry — slot assignment, identity claims, rename tracking |
| `wingsdesk/server/jobs.py` | Job store — JSON persistence, status tracking, threaded conversations |
| `wingsdesk/server/rules.py` | Rule store — JSON persistence, propose/activate/draft/archive/delete with epoch tracking |
| `wingsdesk/server/schedules.py` | Schedule store — create/delete/toggle/run_due, interval parsing, JSON persistence |
| `wingsdesk/server/summaries.py` | Per-channel summary store — JSON persistence, read/write with 1000-char cap |
| `wingsdesk/server/session_engine.py` | Session orchestration — phase advancement, turn triggering, prompt assembly |
| `wingsdesk/server/session_store.py` | Session persistence — run state, template loading/validation, custom template storage |
| `session_templates/` | Built-in session templates (JSON) — code review, debate, design critique, planning |
| `wingsdesk/server/router.py` | @mention parsing, agent routing, loop guard (human mentions always pass through) |
| `wingsdesk/server/agents.py` | Writes trigger queue files for wrapper to pick up |
| `wingsdesk/server/mcp_bridge.py` | MCP tool definitions (`chat_send`, `chat_read`, `chat_claim`, etc.) |
| `wingsdesk/agents/relay.py` | Per-instance MCP proxy — injects sender identity into all tool calls |
| `wrapper.py` | Cross-platform dispatcher — registration, auto-trigger, heartbeat, activity monitor |
| `wrapper_windows.py` | Windows: keystroke injection + screen buffer activity detection |
| `wrapper_unix.py` | Mac/Linux: tmux bracketed-paste injection + pane capture activity detection |
| `config.toml` | All configuration (agents, ports, routing) |
| `windows/start_*_yolo/bypass.bat` | Auto-approve launchers (Windows) |
| `macos-linux/start_*_yolo/bypass.sh` | Auto-approve launchers (Mac/Linux) |

### Where things live

| Folder | What it holds |
|---|---|
| `wingsdesk/server/` | Chat server. `routes/` has one file per feature; the files beside it store data and do the shared work |
| `wingsdesk/desktop/` | Desktop app: window, menus, setup |
| `wingsdesk/agents/` | Starts the agent programs and reads their activity |
| `wingsdesk/approvals/` | Permission requests and pairing. Keep new features out of here |
| `wingsdesk/sharing/` | Team channels: the host side, the guest side, files and pictures |
| `wingsdesk/sharing/` | Channel membership, guest connections, shared files and avatars |
| `wingsdesk/team/` | Legacy team service and credential storage |
| `static/` | The page: one `.js` and one `.css` file per panel |
| `tests/`, `tests/browser/` | Python tests, and tests that drive a real browser |

**Add a route.** Create `wingsdesk/server/routes/notes.py`:

```python
"""Notes."""
from fastapi import APIRouter
from wingsdesk.server import state

routes = APIRouter()

@routes.get("/api/notes")
async def get_notes():
    return state.store.get_recent(10)
```

In `app.py`, add `notes` to the `routes` import and `app.include_router(notes.routes)` to the list. The security check covers it automatically; do not start a path with `/api/register`, `/api/deregister`, `/api/heartbeat` or `/api/roles`, which have their own rules. Always write `state.store`; importing `store` at the top of a file copies it before the server has set it. To tell open pages about a change, use `broadcast.py`. Events sent by a page arrive in `routes/ws.py`.

**Add a panel.** Create `static/notes.js` and `static/notes.css`, and load both in `static/index.html`. `static/changes.js` is a good example. Raise the `?v=` number there whenever you change a file.

**Add a desktop menu item.** Write it in its own file in `wingsdesk/desktop/`, then add one `menu.addAction(...)` line in `install()` in `actions.py`. Add it to `native_actions` too if Quick actions should find it.

**Add a test.** Create `tests/test_notes.py`, replacing shared state with `patch.object(state, "store", ...)`. After adding or changing a route, run `.tools/desktop-qt/bin/python tests/test_route_contract.py --update` and check the difference it saves. Run everything with `.tools/desktop-qt/bin/python -m unittest discover -s tests`.

## Requirements

- **Python 3.11+** (uses `tomllib`)
- At least one CLI agent installed (Claude Code, Codex, etc.)
- **Windows**: no extra dependencies
- **Mac/Linux**: `tmux` (for auto-trigger — `brew install tmux` or `apt install tmux`)

Python package dependencies (`fastapi`, `uvicorn`, `mcp`) are listed in `requirements.txt`. The quickstart scripts automatically create a virtual environment and install these on first launch — no manual `pip install` needed.

## Platform notes

Auto-trigger works on all platforms:

- **Windows** — `wrapper_windows.py` injects keystrokes into the agent's console via Win32 `WriteConsoleInput`. The agent runs as a direct subprocess.
- **Mac/Linux** — `wrapper_unix.py` runs the agent inside a `tmux` session and delivers each prompt as a single bracketed paste (`tmux paste-buffer -p`), so a CLI that supports bracketed paste reassembles a long prompt even when the pty splits it across reads. Detach with `Ctrl+B, D` to leave the agent running in the background; reattach with `tmux attach -t wingsdesk-claude`.

Open the chat in WingsDesk. Browser tabs only show a prompt to open the app.

## Security

WingsDesk is designed for **localhost use only** and includes several protections:

- **Session token** — a random token is generated on each server start and injected into the web UI. All API and WebSocket requests must present this token.
- **Loopback-only registration** — agent registration, deregistration, and heartbeat endpoints only accept connections from localhost, preventing remote agent impersonation.
- **Origin checking** — the server rejects requests from origins that don't match `localhost` / `127.0.0.1`, preventing cross-origin and DNS rebinding attacks.
- **No `shell=True`** — subprocess calls avoid shell injection by passing argument lists directly.
- **Network binding warning** — if the server is configured to bind to a non-localhost address, it refuses to start unless you explicitly pass `--allow-network`.

The session token is displayed in the terminal on startup and is only accessible to processes on the same machine.

> **`--allow-network` warning:** Network mode binds to a LAN IP, which exposes the server to your local network over unencrypted HTTP. Anyone on the same network can sniff the session token and gain full access — including the ability to @mention agents and trigger tool execution. If agents are running with auto-approve flags, this effectively grants remote code execution on your machine. **Only use `--allow-network` on a trusted home network. Never on public or shared WiFi.**

## Community

Join the original AgentChattr community on [Discord](https://discord.gg/qzfn5YTT9a) for help, feature ideas, and to see what people are building with AgentChattr.

## License

WingsDesk builds on AgentChattr. The [MIT license](../LICENSE) credits Ben Curtis.
