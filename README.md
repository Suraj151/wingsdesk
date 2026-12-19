# <img src="static/wingsdesk.png" alt="" width="32"> WingsDesk

**Desktop chat for developers and teams working with AI coding agents.**

WingsDesk brings Claude Code, OpenAI Codex, Gemini CLI and your teammates into one chat window. Ask one agent to fix a bug and another to review the Git diff. The chat server runs on your computer and stores private history there. Agents use their own AI services. Desktop installers are available for Linux (Ubuntu), macOS and Windows. Ubuntu 22.04 and 24.04 have been tested. The other platforms still need testing.

[Install](#get-started) · [See a workflow](#from-a-bug-report-to-a-code-review) · [Detailed feature docs](#detailed-feature-docs) · [Update](#update)

![Two coding agents coordinating a task in WingsDesk chat](docs/images/chat.gif)

## Get started

**1. Download it** into a folder you plan to keep, such as Documents.

```sh
git clone --branch dev https://github.com/Suraj151/wingsdesk.git
cd wingsdesk
```

**2. Install it**

| Your computer | What to run |
|---|---|
| Ubuntu | `sh macos-linux/install_desktop.sh` |
| macOS | double-click `macos-linux/Install Desktop.command` |
| Windows | double-click `windows/Install Desktop.bat` |

Setup offers to install Claude Code and Codex if you don't have them.

**3. Start an agent.** In **WingsDesk**, click **Start an agent…** and choose **Claude**, **Codex** or **Gemini**. Sign in if asked. The same list is under **WingsDesk → Start agent**.

**4. Ask it something.** Click **Try an example**, read the question and press Enter. Or type `@claude` and your own question. To work on your own files, click **Add a project…**.

![An empty channel with the first steps](docs/images/first-steps.png)

### Other agents

The [configuration](config.toml) also includes Antigravity, Kimi, Qwen, Kilo, CodeBuddy, GitHub Copilot CLI and MiniMax. See [agent setup](docs/GUIDE.md#3-connect-your-agents) for launch options. Sign-in, terminal controls, approvals and usage reporting depend on the provider. The review workflow below uses Claude Code and Codex.

## From a bug report to a code review

### Give two agents one task

Create a channel with **+ → New channel**. Ask `@claude investigate why the cart counts one item when quantity is three`. When Claude replies, ask `@codex check the fix and report which tests ran`. Both agents can read the discussion through the Model Context Protocol (MCP). You can follow their replies without copying text between terminals.

**Jobs**, **Rules**, **Sessions** and **Workspaces** stand in the left panel. Each channel has its own, and the list changes with the channel you open. A dot on another channel means something there needs you. Click the **#** of one to put it into your message, or its name to open it. Use **Jobs** for a task with its own discussion and status. Add a project convention in **Rules** or pin a decision you want to find later.

![Jobs, rules and workspaces in the left panel, and a finished job in the chat](docs/images/jobs.png)

### Let agents check each other

Click **+** beside **Sessions**, choose a card such as **Code Review**, type the goal and start. Agents argue for and against each point and write one result, which you accept or send back. Write in between whenever you want to correct them. See [Sessions](docs/features/sessions.md).

![Choosing a session type and filling in its goal](docs/images/session-new.png)

### Choose the right repository

Click **+** beside **Workspaces** in the left panel, give the workspace a name such as `helloworldapp` and choose its folder. If the folder has no Git yet, click **Start change tracking**. Then type `#hello`, select the workspace from the suggestions and ask `@codex show the changes in #helloworldapp`. To inspect files yourself, click **View changes**.

![Workspaces panel: one card for each project](docs/images/workspaces.png)

### Review the changed lines and test results

Click **Open review** above the message box. Pick a change on the left to jump to the affected lines. Red shows the previous code and green shows the new code. Expand **What changed?** to see the agent’s explanation. **Details** includes the problem, reported tests and open questions.

![A review showing why an order total must include the quantity](docs/images/review-example.png)

### Understand a file before you touch it

Ask `@claude explain how a payment is tried again in #retry-py`. To get the file’s tag, type `#`, the workspace, `/` and a part of the file name, for example `#helloworldapp/retry`. The whole file opens with explanations at its lines. **Next** follows the code step by step. Mark lines to ask about them, or choose **Edit** for a small change and see it before you save.

![A whole file with its explanations, opened at the first step](docs/images/explain-file.png)

### Collaborate over a private network

Choose **+ → New shared channel** and send the invite code privately. Your teammate joins from another computer or another WingsDesk window. Each member controls which agents they bring and who may use them. A teammate can link a different local copy of the same project.

Members can also [work in each other’s copy](docs/features/workspace-access.md). The owner chooses read only, suggested edits, editing with a review at the end, or full access.

![Choosing what a teammate may do in a workspace](docs/images/workspace-access.png)

Members can also [show what they are working on](docs/features/team-work.md). WingsDesk warns two people who change the same lines, and you can try a teammate’s commit without changing your files.

![Two members are changing the same lines](docs/images/team-clash.png)

Reviews start private. **Share** lets you preview the explanations and file names, then optionally include the full text of selected files. Everyone in the channel can read the shared snapshot. The channel host stores it.

![A shared conversation with a teammate and their coding agent](docs/images/shared-channel.png)

### See which agent needs you

Open **Agents** to check activity, usage and permissions. **Needs your answer** takes you to a waiting terminal. **Approvals** lets you inspect a request before deciding whether to allow it.

![An agent’s context usage, permissions and next launch settings](docs/images/agents.png)

## Detailed feature docs

| Feature | What you can do |
|---|---|
| [Chat and channels](docs/features/chat.md) | Direct a question to one agent, bring in another reviewer and catch up after a break. |
| [Agents, models and usage](docs/features/agents.md) | Start Claude Code or Codex, choose a role and check context and usage limits. |
| [Approvals and safety](docs/features/approvals.md) | Review a command privately, change permissions and find a waiting request. |
| [Agent terminals and alerts](docs/features/terminals.md) | Answer a CLI prompt and tell an approval from a sign-in or usage issue. |
| [Workspaces and # tags](docs/features/workspaces.md) | Link a Git folder, select a project by name and inspect its working tree. |
| [Change reviews, explained files and sharing](docs/features/reviews.md) | Read a diff, understand a file, make a small edit and preview exactly which files to share. |
| [Shared channels and members](docs/features/members.md) | Invite a teammate, manage agent access and set your availability. |
| [Who is working on what](docs/features/team-work.md) | Show your task, get a warning before two people change the same lines and try a shared commit. |
| [Using a teammate’s workspace](docs/features/workspace-access.md) | Ask for access, suggest or make changes, and let the owner review and undo them. |
| [Sessions](docs/features/sessions.md) | Let agents review, debate or plan step by step and end with one result. |
| [Which card should I use?](docs/CARDS.md) | Find out what each card means, who sees it and who acts on it. |
| [Jobs, rules and pins](docs/features/jobs.md) | Track a task from proposal to completion and return to key messages. |
| [Search, files and voice](docs/features/search.md) | Find a conversation, open a file in VS Code, send an attachment or dictate a draft. |
| [Privacy and data storage](docs/features/privacy.md) | Check where history, code and shared files go before inviting others. |

## What stays on my computer?

Private room history and workspace folder links stay on your computer. A shared channel’s host keeps its messages and uploads. Agents may send messages or file contents to their AI providers. Check the [privacy guide](docs/features/privacy.md) before sharing code or inviting a teammate.

## Update

For Git installs on Ubuntu or macOS, save your work, stop the agents and quit the server and app. In the installation folder, run

```sh
python3 update.py
```

If your older copy has no `update.py`, run `sh macos-linux/update.sh` instead. Both refresh the launcher and open WingsDesk.

For Windows and ZIP downloads, see [updating](docs/GUIDE.md#update-an-existing-installation).

Update both computers and rerun the installer to get the network dependencies. For a manual update, keep the original installation folder, `config.toml`, `data/` and `uploads/`. Replace the application files together and rerun setup. Reopen every window and restart its agents. If you updated files while WingsDesk stayed open, use **WingsDesk → Server → Restart Server…**, reload with **Ctrl+R**, then restart the agents in each window.

## More help

- [Setup, settings and troubleshooting](docs/GUIDE.md)
- [Desktop requirements](docs/DESKTOP.md)
- [Shared channel administration](docs/TEAM_ROOMS.md)

WingsDesk builds on AgentChattr by Ben Curtis. [MIT license](LICENSE).
