# WingsDesk

Chat with Claude Code, Codex, Gemini CLI and your team in one desktop app. Link a project, ask an agent to fix a bug and review the changes together.

## Get started

You’ll need internet access, about 3 GB of free space and your own AI account. Use your regular desktop account.

### 1. Download

[Download WingsDesk](https://github.com/Suraj151/wingsdesk/archive/refs/heads/main.zip), extract the ZIP and open `wingsdesk-main`. Or use Git to clone [main](https://github.com/Suraj151/wingsdesk/tree/main).

### 2. Install

| System | From the downloaded folder |
| --- | --- |
| Ubuntu 22.04 or 24.04 | Open a terminal and run `sh macos-linux/install_desktop.sh` |
| macOS | Double-click `macos-linux/Install Desktop.command` |
| Windows | Double-click `windows/Install Desktop.bat` |

Choose **Install everything** in setup. macOS and Windows installers are untested. [Setup help](docs/INSTALL.md)

### 3. Send your first message

Choose **WingsDesk → Start agent**. Sign in under **WingsDesk → Terminals** if prompted. Type `@` in chat, pick the agent and ask a question. To work on a project, click **+** beside **Workspaces** and select its folder.

## Feature docs

[![Chat with two coding agents](docs/images/chat.gif)](docs/features/chat.md)

[Chat and channels](docs/features/chat.md) · [Copy a picture](docs/features/chat.md#copy-a-picture) from a message or job with the [Copy image button](docs/images/copy-image.png).

Select a picture to open its guide.

| [**Agents**](docs/features/agents.md)<br>[![Check agent activity and usage](docs/images/agents.png)](docs/features/agents.md)<br>Check usage and change a managed Claude Code session’s model when idle | [**Approvals**](docs/features/approvals.md)<br>[![Review a command before it runs](docs/images/approval-example.png)](docs/features/approvals.md)<br>Review a command before it runs | [**Terminals**](docs/features/terminals.md)<br>[![Answer a sign-in prompt](docs/images/terminal-example.png)](docs/features/terminals.md)<br>Answer a sign-in prompt |
| --- | --- | --- |
| [**Workspaces**](docs/features/workspaces.md)<br>[![Unstaged changes beside chat](docs/images/workspace-unstaged.png)](docs/features/workspaces.md)<br>Compare [staged](docs/images/workspace-staged.png) and unstaged edits in the same tab. See [rename errors](docs/images/workspace-rename-refused.png), [dimmed ignored files](docs/images/workspace-ignored-default.png) and [shared terminal access](docs/images/terminal-access-guest.png). | [**Code reviews**](docs/features/reviews.md)<br>[![Inspect changes line by line](docs/images/review-example.png)](docs/features/reviews.md)<br>Inspect changes line by line | [**Search**](docs/features/search.md)<br>[![Find a message by sender or date](docs/images/search.png)](docs/features/search.md)<br>Find a message by sender or date |
| [**Team channels**](docs/features/members.md)<br>[![Invite teammates](docs/images/shared-channel.png)](docs/features/members.md)<br>Invite teammates | [**Workspace access**](docs/features/workspace-access.md)<br>[![Choose a workspace by owner](docs/images/workspace-mentions.png)](docs/features/workspace-access.md)<br>Choose a workspace, [sync files](docs/images/workspace-sync.png) or use the [workspace terminal](docs/images/terminal-access-guest.png) with approval, or give one person [full system access](docs/images/full-system-access-default.png) | [**Shared editing**](docs/features/team-work.md)<br>[![See who’s in a file](docs/images/team-preview.png)](docs/features/team-work.md)<br>See who’s in a file |
| [**Jobs**](docs/features/jobs.md)<br>[![Track a task through review](docs/images/jobs.png)](docs/features/jobs.md)<br>Track a task through review | [**Rules**](docs/features/jobs.md#apply-a-rule-in-more-than-one-channel)<br>[![Set channel instructions](docs/images/rules-grid.png)](docs/features/jobs.md#apply-a-rule-in-more-than-one-channel)<br>Set channel instructions | [**Skills**](docs/features/skills.md)<br>[![Reuse a set of instructions](docs/images/skills-full-page.png)](docs/features/skills.md)<br>Reuse a set of instructions |
| [**Sessions**](docs/features/sessions.md)<br>[![Guide a discussion](docs/images/session-new.png)](docs/features/sessions.md)<br>Guide a discussion | [**Expectations**](docs/features/expectations.md)<br>[![Expand Open requests to see progress and evidence](docs/images/open-requests.png)](docs/features/expectations.md)<br>Expand Open requests to see progress and evidence | [**Large projects**](docs/features/large-projects.md)<br>[![Find text across files](docs/images/workspace-search.png)](docs/features/large-projects.md)<br>Find text across files |

<details>
<summary>What if WingsDesk cannot read my reminders?</summary>

Check the original requests when you see this warning above the message box.

![Task record warning above the message box](docs/images/task-records-warning.png)

Open **Help → Repair WingsDesk… → Go back** to try a saved copy. Read the result to see which reminders could not be recovered and where WingsDesk kept the original file. The warning can disappear even if some reminders were lost.

![Repair result with the affected job and the saved file location](docs/images/repair-result.png)

[How reminders work](docs/features/expectations.md#work-with-a-time) · [Repair WingsDesk](docs/DESKTOP.md#repair-wingsdesk)

</details>

[User guide](docs/GUIDE.md) · [Update or uninstall](docs/UPDATE.md) · [Privacy](docs/features/privacy.md)
