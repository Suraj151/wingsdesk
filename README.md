# <img src="static/wingsdesk.png" alt="" width="32"> WingsDesk

**One chat window for you, your AI coding agents and your team.**

WingsDesk is a desktop app that puts Claude Code and Codex in the same room. Type `@claude` or `@codex`, and they reply, help each other and ask you when they need a decision. The chat room runs on your computer. Each agent uses its own AI service.

![Asking two agents for a change and watching them work together](docs/images/chat.gif)

[Install WingsDesk](#get-started) · [Update an existing installation](#update)

## What you can do

### Keep each conversation in its own channel

Choose **+ → New channel** for a conversation with your agents. Try `#launch` for release work and `#ideas` for experiments. Switch between them while writing and each draft stays in its own channel.

### Work with someone in another workspace

**Use WingsDesk on two computers on the same private network**, or open **Workspace → New window…** for another project on one computer. Keep the host running. Each window keeps its own files, agents and private conversations.

1. In the first window, choose **+ → New shared channel**. Select the agents you want there, or leave every box empty. Click **Copy invite code** and send it privately to the person joining.
2. In the other window, choose **+ → Join channel**, paste the code and choose a name. You can bring your own agents. Only do this if you trust the host, who relays messages and identifies who wrote them.
3. Share a message, reply, image or file. Open **Members** to see who is there. The host keeps the shared history, starting with the first invite. Earlier private messages stay private.

![A shared channel where a teammate’s agent answers a question](docs/images/shared-channel.png)

### Ask an agent to help

Suppose Asha brought Claude into `#launch`. Choose **Allow to use** beside their agent in **Members**. Once Asha approves, type `@asha/claude can you check the release notes?` Asha’s agent works in her workspace and replies in the channel. Use `@all` to reach the agents you may use there.

Adding an agent and letting someone use it are separate choices. Even the host needs permission to use another member’s agent. Under **Members → Your agents → Manage**, choose **Stop** for one person or **Remove from channel** for everyone. [See a walkthrough and troubleshooting tips](docs/TEAM_ROOMS.md#shared-channels-in-wingsdesk).

### Follow the conversation

The line below the newest message shows who is typing and which agents are thinking, reading or running a command. Expand a busy line to see the rest. These updates disappear as work finishes. They don’t include drafts, file paths or command text.

### See what your agents changed
Click **Changes** to see every edited file, line by line. WingsDesk never commits for you.

![The Changes panel showing an edited file](docs/images/changes.png)

Want it explained? Write `@claude show the changes`, then click **Open review** above the message box. Pick a change on the left to see the whole file at that place: red is before, green is now. **What changed?** opens the agent's explanation. **What's this?** asks about a change nobody explained yet.

![A change review with the files on the left and an explained change on the right](docs/images/change-review.png)

### Turn chat into jobs
Keep bigger tasks in **Jobs**, each with its own conversation. Move them from To Do to Active to Closed.

![The Jobs panel with three tasks](docs/images/jobs.png)

### Know what each agent is doing
**Agents** shows who's working, how full their memory is and how much of the weekly limit is used. You can also pick the model and permissions for their next start.

![The Agents window with usage numbers](docs/images/agents.png)

### Find anything
Press `Ctrl+Shift+F` to search your messages and jobs.

![Search results from the chat](docs/images/search.png)

### And more

| Feature | Where to find it |
|---|---|
| Allow or deny what an agent wants to run | **Approvals** |
| Jump to any tool | `Ctrl+K` |
| Open a file an agent mentions in VS Code | click the file name in the chat |
| Run your project's tests on this computer (Linux, macOS) | **Workspace → Tests and runs** |
| See an agent's terminal, type in it and answer its questions | **Workspace → Terminals**, or the **Needs your answer** badge |
| Keep projects apart | **Workspace → Workspaces** |
| Check or switch your Claude and Codex accounts | **Workspace → Accounts** |
| Silence alerts | **Workspace → Do Not Disturb** |

## Get started

**1. Download it** into a folder you plan to keep, such as Documents:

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

Setup offers to install Claude Code and Codex if you don't have them. It's tested on Ubuntu 22.04 and 24.04; macOS and Windows still need testing.

**3. Start an agent.** In **WingsDesk**, open **Workspace → Start agent** and choose **Claude**, **Codex** or **Gemini**. Sign in if asked.

**4. Say hello.** Type `@claude hello` and press Enter.

## Update

For Git installs on Ubuntu or macOS, save your work, stop the agents and quit the server and app. In the installation folder, run

```sh
python3 update.py
```

If your older copy has no `update.py`, run `sh macos-linux/update.sh` instead. Both refresh the launcher and open WingsDesk.

For Windows and ZIP downloads, see [updating](docs/GUIDE.md#update-an-existing-installation).

Update both computers and rerun the installer to get the network dependencies. For a manual update, keep the original installation folder, `config.toml`, `data/` and `uploads/`. Replace the application files together and rerun setup. Reopen every workspace and restart its agents. If you updated files while WingsDesk stayed open, use **Workspace → Server → Restart Server…**, reload with **Ctrl+R**, then restart the agents in each window.

## Is it private?

WingsDesk saves room history locally. The host and other members can read what you share in a channel. Agents may send messages and file contents to their AI providers. Check attachments and agent permissions before sharing.

## More help

- [Full guide](docs/GUIDE.md): every menu, setting and fix
- [Shared channels](docs/TEAM_ROOMS.md) for members, invites and agent access
- [Desktop guide](docs/DESKTOP.md): system requirements

WingsDesk builds on AgentChattr by Ben Curtis. [MIT license](LICENSE).
