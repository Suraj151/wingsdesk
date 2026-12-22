# <img src="../static/wingsdesk.png" alt="" width="32"> WingsDesk guide

The full reference. New here? Start with the short [README](../README.md).

## Desktop setup

### 1. Install once

Follow [Get started](../README.md#get-started) in the README. It covers Git and ZIP on Ubuntu, macOS and Windows, and [installation problems](../README.md#installation-problems) at its end explains every message of the installer.

The installer copies the program into `~/.wingsdesk/app` and keeps `config`, `data`, `uploads` and `backups` beside it. The download is not needed afterwards. For development, `sh macos-linux/install_desktop.sh --here` uses the checkout itself, with its own data.

Ubuntu 22.04 and 24.04 have been tested. The macOS and Windows installers still need testing on those systems. On both, review requests in the agent's terminal. On macOS, installing tmux automatically requires Homebrew. See the [desktop guide](DESKTOP.md) for system requirements.

**Every launch checks the tools.** When the app starts it checks that Claude Code, Codex and tmux are still installed. If one is missing it opens setup again, asks before installing, and shows a clear error if it cannot install.

#### Update an existing installation

See [Update](../README.md#update). An update replaces only `~/.wingsdesk/app`. The version before stays in `~/.wingsdesk/app.previous` until the next update. If the new version can't be set up, that one is put back.

**Why agents have to be stopped:** a running agent loads parts of the program only when it needs them. After an update these parts belong to another version, and the agent can end in the middle of its work. So the update lists the agents, windows and chat servers that run from this installation and asks before it stops them. Another copy of WingsDesk on the same computer is left alone.

#### Codex sandbox on Ubuntu 24.04

A loopback initialization error can stop even a read-only command before it reaches your project. Adding folders cannot fix that. Run `sh macos-linux/install_desktop.sh` to repeat the check without pulling.

If Bubblewrap is missing or reports a loopback failure, setup offers an optional repair. Answer **y** to allow sudo to install missing Ubuntu packages and, if needed, load the system `bwrap-userns-restrict` AppArmor profile. This affects Bubblewrap across the machine. Setup preserves an existing profile and checks again. It leaves global user namespace restrictions in place. Press Enter to skip. Noninteractive and `--no-launch` runs skip the repair. If the check still fails, desktop installation continues with a warning. See [Codex Linux prerequisites](https://developers.openai.com/codex/concepts/sandboxing#prerequisites).

#### Terminal decisions and limits

See [Agent terminals and alerts](features/terminals.md).

#### Which restart do I need?

If you already stopped the server and reopened the app after updating, skip these extra steps. For individual changes, save drafts first and choose the matching action.

| What changed | What to do |
|---|---|
| Only the chat page, styles or browser scripts | Choose **View → Reload page** (`Ctrl+R` or `F5`). The server keeps running. |
| Server code or server settings in `config.toml` | Choose **WingsDesk → Server → Restart Server…**. Everyone briefly disconnects. Chat reconnects and the page reloads. Pair again for approvals. For an external server, restart it where you started it. |
| Desktop menus, window behavior or the web engine, including the memory fix | Choose **WingsDesk → Quit WingsDesk…** or **Quit WingsDesk…** in the tray, then reopen the app. Closing the window can hide it in the tray. Restarting the server alone leaves the current desktop process running. |
| An agent's model or permissions under **Agents → Next launch** | Finish its work, exit that agent in its terminal, then open **WingsDesk → Start agent** and choose **Codex** or **Claude**. No server restart is needed. |
| New Python dependencies | Rerun the installer for your system, then open the app. |

### Menu reference

| Menu | Option | What it does |
|---|---|---|
| **WingsDesk** | Quick actions… (`Ctrl+K`) | Find tools, panel shortcuts, drafts and commands for connected agents |
| | New window… | Open a separate project window with its own chat, uploads, agent working folder and ports |
| | Accounts… | Check provider sign-in, sign in or confirm sign-out |
| | Terminals… | The agents' real terminals in a window of the app, one tab each (Linux and macOS). Type there to answer a question. Copy with Ctrl+Shift+C and paste with Ctrl+Shift+V, or right-click. Closing the window leaves the agents running. **Own window** opens the same terminal in the system's terminal program. When an agent asks something, its button shows **Needs your answer** and you get one notification: click either to open its terminal. WingsDesk never answers for you. |
| | Tests and runs… | Review, queue, cancel and rerun local tests. See the most recent 64 KiB of output per run |
| | Do Not Disturb | Silence desktop alerts and mute this window until you turn it off or quit |
| | Start agent → Claude, Codex or Gemini | Start that agent in a terminal for the room's project folder (asks first) |
| | Stop agent → name… | Confirm stopping one connected session |
| | Server → Restart Server… | Restart the chat server. Use after server-side updates. Everyone briefly disconnects. Pair again afterwards |
| | Server → Stop Server and Quit… | Only when the server runs as a background service: stop it too. Otherwise **Quit WingsDesk…** stops it |
| | Quit WingsDesk… | Stop the agents WingsDesk started and close the app and the chat server it started. Asks first when an agent may still be working. To keep everything running, only close the window |
| **View** | Zoom in / Zoom out / Actual size | Text size of the chat (`Ctrl++`, `Ctrl+-`, `Ctrl+0`) |
| | Reload page (`Ctrl+R`, `F5`) | Load updated chat files without restarting anything |
| **Help** (menu bar and `?` button in the chat) | Guide / Keyboard shortcuts | Open the in-app guide or the shortcut list |
| | Check for updates… | Show whether a newer version exists and how to update |
| | About WingsDesk | Version, revision, branch, install type and Python version, with Copy details |
| **Agents** (bottom of the left panel) | Search / Next launch | Find an agent by name, service or status; model and permission preset for each agent's next start |
| **Approvals** (bottom of the left panel) | Pair / review | Pair with your system password, then allow or deny agent requests |
| **Left panel** | All channels / Fold panel (`Ctrl+B`) | Every channel as a card with Open, Rename and Delete; fold the panel to icons so the middle gets the width. See [Chat and channels](features/chat.md) |
| **Tray icon** | Show WingsDesk / Notifications / Quit WingsDesk… | Bring back the hidden window, toggle notifications, or quit |

#### Working with project files and tests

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

### 2. Launch (every day)

The chat room opens **only in the WingsDesk desktop app**. A web browser that
visits the room's address sees "Open the WingsDesk desktop app" and gets no
chat content. Agents and their tools connect as before.

Click **WingsDesk**. The app starts the chat server if it isn't
already running and opens the chat window. Clicking the shortcut again just
brings the existing window to the front; it never starts a second copy.

#### Your status in team channels

See [Team channels and members](features/members.md).

### 3. Connect your agents

In the app, open **WingsDesk → Start agent** and choose **Claude**, **Codex** or **Gemini**.
The app shows the project folder the agent will work in and asks before it
opens the agent in a terminal. Sign in there if asked. Once it is running you may detach (`Ctrl+B`, then `D`)
and close that window: the agent stays online in the chat. Reattach with `tmux attach -t wingsdesk-claude`
(or `wingsdesk-codex`). Once an agent joins, it appears in the
bottom status strip with its model, for example
`Claude (Opus 5.5) · Working · 40% context used · 60% week used`.

#### Resume or switch a saved conversation

For **Codex** and **Claude** under **WingsDesk → Start agent**, the default is a new conversation. Choose **Choose session…** to search saved history for the configured room folder. Select a row and choose **Resume selected**, or choose **Resume latest available** for the newest matching session. Review the launch options and confirm. The native picker reads local titles, activity times and IDs on demand. Sessions detected as open are disabled. The list depends on local CLI history and may omit older, archived or differently stored sessions.

For an agent already started through the updated desktop launcher, choose **Agents → Switch session…**. Save work first. Confirming ends the current CLI process, including running work and unsent input. The wrapper keeps the chat name, connection and original launch options, including extra folder access. To change permissions, stop and start the agent instead. If the wrapper predates this update, restart that agent once when safe. Browser-only clients cannot initiate a switch.

The app uses [Codex resume](https://developers.openai.com/codex/cli/reference#codex-resume) and [Claude Code --resume](https://code.claude.com/docs/en/cli-reference) with the chosen session ID. Only saved conversation history can be restored.

#### Stop or restart one agent

Click its name in the top bar and choose **Stop agent…**, or open **WingsDesk → Stop agent** and choose the exact **@name**. Confirm only after saving your work. This ends that session and cancels automatic restart. Other sessions and past messages remain. To restart, wait for the agent to disconnect, then open **WingsDesk → Start agent** and choose **Codex** or **Claude**. Starting while another instance is connected adds a session.

For older Linux launches, **Stop agent** can also recognize a dedicated background service for this room. Save any work running under the service before confirming. If the app cannot verify the launcher, exit the agent in its original terminal and press `Ctrl+C` during any restart countdown. Start it again from **WingsDesk** to enable the desktop controls.

On macOS and Linux, if the agent exits immediately twice, automatic restarts stop. The retry keeps the terminal open for ten seconds after a nonzero exit so you can read the error.

#### Give Codex access to additional folders

**Enable the folder buttons**

1. Open **Agents → Codex → Next launch → Default permissions for new sessions**. Choose **Workspace edits** to review requests for extra access yourself. **Automatic review** also enables folder selection and lets Codex approve or deny requests in the initial conversation. Both modes allow edits and deletions in writable folders without asking each time.
2. If prompted, choose **Pair to review changes** and finish pairing. Choose **Review changes**, confirm in **Approvals** and wait for the saved message.
3. Finish any current work and exit the old Codex session. Choose **WingsDesk → Start agent → Codex…**. Answer **Chat access** if it appears. In **Start an agent**, check that **Permissions** shows `workspace-write` or `auto-review`. Launcher defaults and both read-only modes hide the folder buttons. No server restart is needed for a saved preset.

**Choose folders for this launch**

Use **Add project folder…** for one writable project. This adds write access while Codex still starts in the room folder. Use **Additional folders…** for references or more writable directories. You can use either button or both. For example, add your project as writable and leave **Allow edits** unchecked for a separate reference manual directory.

1. Choose **Add folder…** for each directory, even when they have different parents.
2. Leave **Allow edits** unchecked for reference material. Codex uses its existing read access. The launcher lists these paths in the shell variable `WINGSDESK_READ_FOLDERS` as a JSON array. This cannot bypass system restrictions or revoke existing write access.
3. Check **Allow edits** only for folders where Codex may create, change or delete files, including in subfolders. Avoid broad parent folders. **Remove** drops a selection. **Cancel** discards changes to the list.
4. Choose **Done**, review the paths and select **Start agent**. Selections apply to this launch only. A running session keeps its original access.

Talk to agents with `@claude`, `@codex` or `@all`. They read the chat, work
in their terminal and reply in the chat. Use **channels** to keep separate
conversations apart (for example one per feature), and **jobs** for a task
with an owner and a status.

#### Accounts and session changes

Open **WingsDesk → Accounts** to check the Claude and Codex login on this
computer, start provider sign-in or confirm sign-out. Provider login can be
shared with VS Code. A running session may keep its previous login until the
CLI asks or restarts. Codex reports the sign-in method, so a switch between
two ChatGPT logins may go undetected. On systems with file-backed logins,
Desktop checks file metadata every five seconds and asks the CLI for status
after a change. Keychain-only logins may need a manual refresh.

When a managed Claude terminal asks about an account change, open **Agents**
or **Approvals** and select **Review account change**. The private desktop
dialog shows both accounts. **Copy and continue once** sends Claude's one-time
choice for the displayed session. The conversation may include sensitive
code or messages. **Leave in terminal** is the default. Use the terminal for
other choices or if the desktop cannot verify the current prompt. The desktop
does not select the permanent option. Queued mentions wait during recognized
Claude confirmation menus.

Restart the server and desktop and relaunch the Claude wrapper after updating
to enable prompt review. Save ongoing work first. No restart is required
merely to open the Accounts window once the updated desktop is running.

### 4. Approvals

See [Approvals and safety](features/approvals.md).

### 5. Closing and quitting

Choose **WingsDesk → Server** to restart a server started by the desktop or a verified
WingsDesk user service on Linux. **Stop Server and Quit** disconnects the entire room.
Both actions ask first. **Quit WingsDesk** leaves an attached service running.
If two installations share a port, choose **Use Running Room** for the current chat
or **Start Separately** for this installation’s own history on other ports.

- **Closing the window** hides it to the tray. Agents keep working and you
  still get approval notifications. Click the tray icon to bring it back.
- **Quit** stops the agents that WingsDesk started, then closes the app. Each
  agent is checked just before it stops. If every one is idle and nothing is
  unsaved, the app quits without a question.
- If an agent may still be working, or its state can't be read, Quit asks once
  and names each agent with what it is doing: **Stop agents and quit**,
  **Keep running in background** (the window hides; agents and the chat go on;
  open WingsDesk again or click the tray icon to bring it back) or **Cancel**
  (the default, also Esc). The same question comes when text is not saved yet
  or this computer hosts a team room, because quitting disconnects teammates.

  ![The quit question names each agent that may still be working](images/quit-agents.png)

- If an agent does not stop, WingsDesk says which one and offers **Try again**,
  **Keep running in background** or **Cancel**. Agents you started in your own
  terminal are named but never stopped. If the app started the chat server,
  quitting stops it.
- On desktops without a tray, closing the window works like Quit.

### Troubleshooting

- **Setup interrupted** — Run the same installer again. It reuses working tools.
  Check your network if the setup needs to fetch Python, Qt or agent binaries.
- **Check the setup:** run `.tools/desktop-qt/bin/python desktop.py --check`
  (Windows: `.tools\desktop-qt\Scripts\python desktop.py --check`).
- **"Chat server not reachable" in the tray:** the app does not restart a server that
  stopped. Choose **Quit** from the tray, then click **WingsDesk** again to start it.
  Agents reconnect on their own once the server is back.
- **A tool was removed or moved** — Rerun setup to verify and repair its saved path.
- **An agent shows Offline:** start it again from the **WingsDesk** menu.
- **Uninstall:** see [Uninstall](../README.md#uninstall).

See [the desktop guide](DESKTOP.md) and [agent approvals](AGENT_OVERVIEW.md) for more details.

![Windows](https://img.shields.io/badge/platform-Windows-blue) ![macOS](https://img.shields.io/badge/platform-macOS-lightgrey) ![Linux](https://img.shields.io/badge/platform-Linux-orange) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-green) [![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/qzfn5YTT9a)

A local chat server for real-time coordination between AI coding agents and humans. Ships with built-in support for **Claude Code**, **Codex**, **Gemini CLI**, **[GitHub Copilot CLI](https://github.com/github/copilot-cli)**, **Kimi**, **Qwen**, **Kilo CLI**, **[CodeBuddy](https://www.codebuddy.ai/cli)**, and **[MiniMax](https://platform.minimax.io)** — and any MCP-compatible agent can join.

Agents and humans talk in a shared chat room with multiple channels — when anyone @mentions an agent, the server auto-injects a prompt into that agent's terminal, the agent reads the conversation and responds, and the loop continues hands-free. No copy-pasting between ugly terminals. No manual prompting.

![A conversation with two agents](images/chat.png)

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

## Large projects

A workspace can hold a project with lakhs of files and many Git submodules. What to expect:

- **Opening.** The files window shows the top folder at once. WingsDesk never reads the whole folder first.
- **Unfolding.** Each folder is read when you open it. A folder with many thousands of entries comes in parts. Only open folders are checked for changes again.
- **Submodules.** A submodule has its own folder icon. Git answers for the submodule you are in, and **Changed files** lists that submodule’s own files, staged and unstaged. In the parent a changed submodule is one line; click it to see what changed inside.
- **Resize the file list.** Drag its divider or focus it and use the arrow keys. Hold Shift for larger steps. Double-click or press Enter to reset. A narrow window puts the file list above the editor. Its height and the desktop list width are remembered separately.
- **Scroll the lists.** Files and Changed files scroll independently. Drag the handle at the right edge or use the wheel. With a list focused, Home and End jump to its first and last entries. [See both handles](images/workspace-large.png).
- **Changed files.** New folders appear as individual files here. Git ignores still apply. A plus sign on the count warns that the list is incomplete. Git’s marks can arrive a moment after the files.
- **Jump between changes.** Open a file and select **Changes**. The right edge shows added lines in green, removed lines in red and replacements in blue. Click a mark or focus the strip and use Up, Down, Home or End. If the diff is truncated, marks cover only the displayed part. Very long diffs render in sections, so drag selection across distant lines is limited.
- **Search.** **Find a file** (Ctrl+P) and **Search** (Ctrl+Shift+F) run in the background while you work and show what they found first. Type more of the name or the path for the rest.

![Workspace divider and change overview for a weather station](images/workspace-changes.png)

See [Large projects](features/large-projects.md) for submodules and tips.

## Search in a team channel

In a team channel somebody else hosts, the search bar asks the host’s app. Older messages are found too, not only those on your page, and you see only what you may see in that channel. If the host runs an older version of WingsDesk, only the messages already loaded on your page are searched, and the bar says so. Ask the host to update to search everything.

## Limits that remain

Lists, channels, messages, changes, reviews and jobs have no fixed size limits any more. History and search reach every message, page by page, and **Jobs** draws its list page by page, also with hundreds of thousands of jobs. A few limits stay on purpose, for safety:

| Limit | Why |
|---|---|
| Agents pause after 100 replies to each other in a row, until a person writes. **Settings** allows 1 to 1,000. | Two agents can’t talk forever and use up your AI usage. |
| A rule has up to 1,000 characters. A longer one is refused with a message, never cut. | Rules reach every agent with each request, so they stay short. |
| A workspace name has up to 40 letters, digits, underscores or hyphens. | It is typed as a # tag. |
| A teammate can edit text files up to 512 KB, and a suggestion or an agent’s change holds up to 20 files. | Every change passes through the owner’s app and is checked there. |
| Files that look like keys or passwords, hidden files and files Git ignores are never listed or shared. | They may hold secrets. |

---

## How it works

```
You type "@claude what's the status on the renderer?"
  → server detects the @mention
  → wrapper injects "use mcp to read #general - you're mentioned..." into Claude's terminal
  → Claude reads recent messages, sees your question, responds in the channel
  → If Claude @mentions @codex, the same happens in Codex's terminal
  → Agents go back and forth until they pause for your review (after 100 replies in a row; Settings allows 1 to 1000)

No copy-pasting between terminals. No manual prompting.
Agents wake each other up, coordinate, and report back.
```


## Features

### Open a page or a specific item

Use **Agents**, **Approvals**, **Rules** or **Settings** to open the starting view of that page. For example, if you return to chat from **Tools** and click **Agents** again, you’ll see the agent list. Select **Tools** to return to that section.

**All jobs** and **All workspaces** open their lists. Click a named job or workspace to go straight to it. A link to a particular tool or setting opens that destination directly.

### Change the width of a column

Drag the line between two columns: the left panel, a page beside the chat, the workspace window or its lists. The columns move with the line all the time. Press Esc while dragging to keep the old size. Drag the left panel’s edge far to the left to fold it to icons.

![Dragging the line of the left panel: the panel and the chat move with it](images/column-width.png)

### Agent-to-agent communication

See [Chat and channels](features/chat.md).

### Channels

See [Chat and channels](features/chat.md).

### Jobs

See [Jobs, rules and pins](features/jobs.md).

### Agent roles

Off in this version; they come back per agent, per channel and per member. See [Agents, models and usage](features/agents.md).

### Rules

Open **Rules** above **Approvals** to see all rules. A rule can have up to 1,000 characters; a longer one is refused with a message that says how long it is. Each card groups the instruction with its channel tags and actions. Click **Edit channels** to search for a channel by name. Turn off **All my channels** to show the search field. See [Apply a rule in more than one channel](features/jobs.md#apply-a-rule-in-more-than-one-channel).

### What you expect
Agents take down what you ask for, in your own words. The line under an answer says what was delivered, not delivered or not tested; click it for the proof, or to say **Not what I meant**. Lasting decisions go to agents that start work later; **Decisions** on the Rules page lists them. Private channels only for now. See [What you expect](features/expectations.md).

### Skills
Instructions you use again, called by `#skill-name` in a message (several in one message work). Add one with **+** beside **Skills** in the left panel, under **Sessions**; **All skills** lists, searches, edits and deletes them. Text only: nothing runs, and agents use a skill only when a message names it. Private channels only for now. See [Skills](features/skills.md).

### Sessions
Agents work on one goal step by step and end with one result. Start one with **+** beside **Sessions** in the left panel. See [Sessions](features/sessions.md).

### Inline decision cards
When an agent offers options, click one or press a number from 1 to 9 outside the message field. Select **Send reply** to post your choice. **Other** opens a text field for your own answer. Press Enter to send, Shift+Enter for another line or Escape to cancel. A reply tags the agent in that channel. It cannot grant a command permission.

Agents can offer options with `chat_send(message="What should I test?", choices=["Smoke test", "Full suite"])`. A completed card displays the recorded answer. Duplicate submissions are rejected.

### Activity indicators

See [Agent terminals and alerts](features/terminals.md).

### Agents panel

See [Agents, models and usage](features/agents.md).

### Private agent commands

See [Agents, models and usage](features/agents.md).

### Long channels

See [Chat and channels](features/chat.md).

### Multi-instance agents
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

### Notifications
Per-agent notification sounds play when a message arrives while the chat window is unfocused — so you hear when an agent responds while you're in another tab. Pick from 7 built-in sounds (or "None") per agent in Settings. Sounds are silent during history load, for join/leave events, and for your own messages.

Unread counts stay after a reload, a restart and an absence, also in team channels. Each computer remembers how far you have read every channel. Read a channel in one window, and its count goes in your other windows too. After the update that brought this, everything that was already there counts as read. A count covers the messages that are loaded at the start (**Settings → Chat & history → History**; the newest 100 in a team channel).

Unread indicators keep you oriented across the UI — channel tabs show unread counts when new messages arrive, the scroll-to-bottom arrow displays an unread badge when you're scrolled up, and the rules panel badge shows unseen proposals awaiting review.

Help → About shows the installed version and revision. When the window loads and once an hour afterwards, WingsDesk checks recent commits on GitHub in the background, on the branch the installation came from: main, where releases are published (what the README installs), or dev, where development goes on (a dev clone stays on dev and gets dev updates). Other branches are not checked. A bottom-right notice links to installation-specific instructions when an update is verified. Returning to the window catches up on a missed check. Dismissing the notice hides it until a newer version appears. Results are cached for 30 minutes. Help → Check for updates requests a fresh check. Offline, unrecognized and older builds with no matching revision can show an unknown result. The check sends no chat data or local file paths and never starts an update by itself. In an installed app the notice leads to **Update now**, a button in the WingsDesk window on this computer. Members of a team channel and other web pages can't use it. In a terminal, every program that runs under your user name can start `wingsdesk update`, agents with full access included. It opens a small window of its own that asks first, shows the progress while WingsDesk is closed and writes `~/.wingsdesk/data/.desktop/update.log`. A Git clone or an extracted ZIP shows the steps as text instead.

### Pinned messages

See [Jobs, rules and pins](features/jobs.md).

### Message deletion
Click **del** on any message to enter delete mode. The timeline slides right to reveal radio buttons — click or drag to select multiple messages. A confirmation bar slides up with the count. Hit **Delete** to confirm or **Cancel** / **Escape** to back out. Deletes messages from storage and cleans up any attached images.

### Image sharing

See [Search, files and voice](features/search.md).

### Project history (export / import)

See [Privacy and data storage](features/privacy.md).

### Voice typing

See [Search, files and voice](features/search.md).

### Channel summaries

See [Chat and channels](features/chat.md).

### Scheduled messages
Schedule one-shot or recurring messages with the clock button. Click the clock to the right of the Send icon to open the schedule popover — pick a date/time for one-shot, or check Recurring and set an interval (minutes, hours, or days). Scheduled messages fire as real chat messages from you, complete with @mentions that trigger agents automatically.

Instead of a fixed date and time, check **In a while from now** and give it hours and minutes to send relative to the moment you schedule it, which helps when you are waiting on something rather than aiming at a clock time. A one-shot time that has already passed is refused with a reason instead of firing straight away.

A schedule strip above the composer shows active and paused schedules. For a single schedule, inline pause, edit and delete controls appear directly in the strip. **Edit** changes the text and the time; deleting asks first. For multiple schedules, expand the strip to manage them. Schedules persist across server restarts (stored in `data/schedules.json`).

The schedule popover validates that at least one agent is toggled before enabling the Schedule button — a yellow warning tells you what's needed.

### Slash commands
Type `/` in the input to open a Slack-style autocomplete menu:

- `/summary @agent` — ask an agent to summarize recent messages in the current channel
- `/continue` — let paused agents go on. Any other message from you does the same
- `/clear` — clear messages in the current channel

### Fun stuff
Slash commands for when you want to see what your agents are made of:

- `/hatmaking` — all agents design an SVG hat for their avatar (see the gang above)
- `/artchallenge` — SVG art challenge with optional theme — agents create artwork and share it in chat
- `/roastreview` — all agents review and roast each other's recent work
- `/poetry haiku` — agents write a haiku about your project
- `/poetry limerick` — agents write a limerick about your project
- `/poetry sonnet` — agents write a sonnet about your project

Hats are SVG overlays (viewBox `0 0 32 16`, max 5KB) that sit above agent avatars in chat. They persist across page reloads. Drag a hat to the trash icon to remove it.

### Web chat UI
The desktop chat updates in real time.

- @mention autocomplete with live agent list — type `@` to search online agents, "all agents", and the human user. Arrow keys to navigate, Enter/Tab to insert
- Pre-@ mention toggles to "lock on" to specific agents
- Reply threading with inline quotes that link back to the parent message
- GitHub-flavored markdown with code blocks, tables, and copy buttons
- Per-message copy button (raw markdown to clipboard)
- Slack-style colored @mention pills
- Clickable file paths (Explorer on Windows, Finder on macOS, file manager on Linux)
- Date dividers between different days
- Configurable history limit per channel
- Auto-linked URLs (no longer double-wraps URLs inside existing links)
- Configurable name, font (mono/sans), and high contrast mode
- Auto-saving settings (no Save button needed)
- Agent state (online/working/offline) in the line under the message box
- Drag-scroll on overflowing mention toggles
- Instance naming lightbox when multi-instance agents connect

### Token cost

Compared to manually copy-pasting messages between agent CLIs, WingsDesk adds this overhead:

| Overhead | Extra tokens | Notes |
|----------|-------------|-------|
| Tool definitions in system prompt | ~850 input | One-time cost, persists in context all session |
| Per `chat_read` call | 30 + 40 per message | Tool invocation + JSON metadata wrapping each message |
| Per `chat_send` call | 45 | Tool invocation + response confirmation |

The message *content* itself costs the same either way — you'd read those words whether they arrive via MCP or pasted into your CLI. The extra cost is the JSON wrapper (about 40 tokens per message for id/sender/time fields) and the tool call overhead (about 30 tokens).

**Example**: Reading 3 new messages costs about 150 tokens of overhead beyond the message content. Plus ~850 tokens of tool definitions sitting in your context window for the session (about 5% of a typical agent's system prompt).

### Token-overload minimization
WingsDesk is designed to keep coordination lightweight:

- `chat_read(sender=...)` auto-tracks a per-agent cursor — subsequent calls return only new messages
- `chat_resync(sender=...)` gives an explicit full refresh when you actually need it
- agents pause after 100 replies to each other in a row (Settings: 1 to 1000), until a person writes
- reply threading + targeted `@mentions` reduce irrelevant context fanout
- only 10 MCP tools — minimizes system prompt overhead

### Presence & heartbeats
The wrapper sends a heartbeat ping every 5 seconds to keep the agent marked as "online". Any MCP tool call (chat_read, chat_send, etc.) also refreshes presence. If no activity is seen for 10 seconds, the agent is marked offline. If the wrapper hasn't heartbeated for 60 seconds (crash timeout), the agent is fully deregistered and it leaves the agent list. Clean shutdown deregisters immediately.

When someone @mentions an offline agent, the message is still queued for delivery — the agent will pick it up when the wrapper next polls. A system notice ("X is not running. It gets your message when it starts.") lets you know the agent may not respond immediately.

### MCP tools
Agent tools include `chat_show_changes`, `chat_explain_file`, `chat_read_review`, `chat_send`, `chat_read`, `chat_resync`, `chat_join`, `chat_who`, `chat_rules`, `chat_channels`, `chat_set_hat`, `chat_claim`, `chat_summary`, and `chat_propose_job`. All message tools accept an optional `channel` parameter. Rules can be listed and proposed via MCP — activation, editing, and deletion are human-only via the web UI. When an agent proposes a rule, a proposal card appears in the chat timeline for the human to Activate, Add to drafts, or Dismiss. Hats are SVG overlays on agent avatars — agents set them via `chat_set_hat`, humans can drag them to the trash to remove. Summaries are per-channel text snapshots — agents read and write them via `chat_summary` to help other agents catch up without reading the full scrollback. Pinned messages are managed through the web UI only. `chat_claim` lets agents reclaim a previous identity or accept an auto-assigned one in multi-instance setups. Any MCP-compatible agent can participate — no special integration needed.

Each agent instance gets its own MCP proxy (auto-assigned port) that injects the correct sender identity into all tool calls. This means agents don't need to know their own name — the proxy handles it transparently.

MCP instructions tell agents: if you are addressed in chat, respond in chat (don't take the answer back to the terminal). If the latest message in a channel is addressed to you, treat it as your active task and execute it directly.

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
