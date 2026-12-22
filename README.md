# <img src="static/wingsdesk.png" alt="" width="32"> WingsDesk

**Desktop chat for developers and teams working with AI coding agents.**

WingsDesk brings Claude Code, OpenAI Codex, Gemini CLI and your teammates into one chat window. Ask one agent to fix a bug and another to review the Git diff. The chat server runs on your computer and stores private history there. Agents use their own AI services. Desktop installers are available for Linux (Ubuntu), macOS and Windows. Ubuntu 22.04 and 24.04 have been tested. The other platforms still need testing.

[What's new](#whats-new) · [Install](#get-started) · [Installation problems](#installation-problems) · [See a workflow](#from-a-bug-report-to-a-code-review) · [Detailed feature docs](#detailed-feature-docs) · [Update](#update)

![Two coding agents coordinating a task in WingsDesk chat](docs/images/chat.gif)

## What's new

- [Drag the left divider](docs/images/column-width.png) to resize the panel. The chat moves with it. Press Esc to keep the old width. In a narrow window, [open Skills with the star button](docs/images/skills-narrow.png).
- Team edits warn you when someone else changed a [job title](docs/images/member-conflict-title.png) or [rule](docs/images/member-conflict-rule.png). Copy your draft before reopening the latest version. See [removed rules](docs/images/member-rule-gone.png) and what happens in [Members](docs/images/member-removed.png) and [Jobs](docs/images/member-removed-jobs.png) when access ends.
- **Folders of any size open.** Each folder is read when you unfold it. Submodules have their own icon, and Git follows the submodule you are in. See [Large projects](docs/features/large-projects.md).
- **One search bar everywhere**, with **Aa** (match case), **ab** (whole words) and **.\*** (regular expression), and filters that show their counts. A single highlighted border follows the active field. See [Search](docs/features/search.md#the-search-bar) and the [sender filter](docs/images/search-sender.png).
- **Choose your colours** in **Settings → Appearance → Theme**. [VS Code dark](docs/images/theme-vscode.png) looks like VS Code’s own dark theme.
- **Open a channel with unread messages** to start at the first unread reply. [See the reading position](docs/images/unread-start.png).
- **Settings are grouped in tabs**: General, Appearance, Notifications & sounds, Chat & history, Agents, Rules, Keyboard shortcuts and About. Agent settings are under **Agents**, the rules reminder under **Rules**. Search finds any setting.
- **Fold the left panel** above **Channels** to open items by their initials. Hover for full names. Move the button to the bottom in **Settings → Appearance → Fold panel button**. See [Chat and channels](docs/features/chat.md).
- **Rules can have up to 1,000 characters.** See [Jobs, rules and pins](docs/features/jobs.md#apply-a-rule-in-more-than-one-channel).
- **No more size limits** for team channels (the 20-channel and 16,384-character limits are gone) or for Changes and reviews (the 1,000-file, 40-file and 8-second limits are gone).
- **History and search reach every message**, page by page, and **Jobs** draws page by page, also with hundreds of thousands of jobs.

Install from `main`, as below. The limits that remain, and why, are in the [guide](docs/GUIDE.md#limits-that-remain).

### Add emoji to a message

Click the smiley beside **Attach** in a channel or job, or beside **Send** in a file discussion. Search by name or browse the categories. Choose an emoji to insert it at the cursor or replace selected text. Your message stays in the draft until you send it.

Use the arrow keys and **Enter** to choose, or **Esc** to close. **Recent** keeps the last eight choices in this browser.

![Searchable emoji picker in a channel draft](docs/images/emoji-picker.png)

Hover over a message or use Tab to reach the five quick reactions. In chat, the standard actions stay on top. Choose 👍, 🙏, 😂, ❤️ or 😢 in the second row. The counts at the bottom right show how many people chose each emoji. In the hover panel, choose another emoji to switch, or the same one again to remove your reaction. A reaction never answers an approval request.

![Standard chat actions above five reactions and grouped counts](docs/images/message-reactions.png)

The action panel closes when your reaction is saved. If saving fails, it stays open so you can retry. Move the pointer away and back, or use Tab, to open it again.

![Saved thumbs-up with the message actions closed](docs/images/reaction-saved.png)

Click a count or press Enter on it to see who reacted. Filter by emoji or choose **All**. This list is read-only, including your own row. Press Escape or click × to close it.

![Four people and their reactions in the read-only list](docs/images/reaction-list.png)

## Get started

### Before you start

| | What you need |
|---|---|
| Computer | Ubuntu 22.04 or 24.04 with a desktop. macOS and Windows have installers too, but we haven't tested them yet. |
| Internet | For the first setup. It downloads several hundred megabytes. |
| Disk space | About 3 GB free |
| AI account | Your own account for Claude, Codex or Gemini. WingsDesk doesn't include one. |

You don't need Python: setup fetches its own copy if yours is missing or too old. Use your normal account, not root or `sudo`.

### 1. Download

The download only brings the files. Setup puts WingsDesk into its own folder, so it doesn't matter where you download it, and you can delete the download afterwards.

**With Git**

```sh
git clone --branch main https://github.com/Suraj151/wingsdesk.git
cd wingsdesk
```

**Without Git**

1. Download the [ZIP](https://github.com/Suraj151/wingsdesk/archive/refs/heads/main.zip).
2. Extract it completely, for example into Downloads. Don't start anything from inside the ZIP.
3. Open the new folder `wingsdesk-main`. You see this README and the folders `macos-linux` and `windows`.

### 2. Install

**Ubuntu**

1. Open a terminal in the downloaded folder: right-click an empty spot in it and choose **Open in Terminal**. After `cd wingsdesk` you are already there.
2. Run

   ```sh
   sh macos-linux/install_desktop.sh
   ```

3. Ubuntu 24.04 may ask `Apply this system repair? [y/N]`. Codex needs it to run commands safely. Type `y` to allow it, or press Enter to skip it. It changes system packages, so it asks for your `sudo` password. On a computer managed by your company it may not be offered: ask your administrator.

**macOS**

1. Install [Homebrew](https://brew.sh) if you don't have tmux. Setup uses it to get tmux, which keeps the agents running.
2. Double-click `macos-linux/Install Desktop.command`.

**Windows**

Double-click `windows/Install Desktop.bat`. A black window shows the progress. Leave it open until WingsDesk appears.

**On every system**, a setup window opens next:

- **Install everything** fetches what is missing of Claude Code, Codex and tmux (no tmux on Windows), only for your user.
- **Turn on approvals** (Ubuntu only) lets you answer the agents' requests in WingsDesk and asks for your password once. With **Not now** you answer them in the agent's terminal.

WingsDesk then opens by itself. Next time, start it from your applications or the Start menu. On Ubuntu and macOS you can also type `wingsdesk` in a new terminal.

**Where everything lies:** in the hidden folder `.wingsdesk` in your home folder.

| Folder | What is in it |
|---|---|
| `app` | The program. An update replaces it. |
| `config` | Your settings, such as `config.toml` |
| `data` | Chats, jobs and rules |
| `uploads` | Files and pictures from the chats |
| `backups` | Restore points |

You can now delete the download.

### 3. Start an agent

Open **WingsDesk → Start agent** and select **Claude**, **Codex** or **Gemini**. Open **WingsDesk → Terminals** to sign in or answer setup questions. Setup doesn't install Gemini CLI, so [install it](https://github.com/google-gemini/gemini-cli) first if you want to use it.

### 4. Ask it something

Type `@`, select the agent you started and ask a question. For example, send `@claude what can you help me with?` To work on your files, click **+** beside **Workspaces** and select your project folder.

![An empty channel with the first steps](docs/images/first-steps.png)

Something went wrong? See [installation problems](#installation-problems) at the end of this page.

### Other agents

The [configuration](config.toml) also includes Antigravity, Kimi, Qwen, Kilo, CodeBuddy, GitHub Copilot CLI and MiniMax. See [agent setup](docs/GUIDE.md#3-connect-your-agents) for launch options. Sign-in, terminal controls, approvals and usage reporting depend on the provider. The review workflow below uses Claude Code and Codex.

## From a bug report to a code review

### Give two agents one task

Create a channel with **+ → New channel**. Ask `@claude investigate why the cart counts one item when quantity is three`. When Claude replies, ask `@codex check the fix and report which tests ran`. Both agents can read the discussion through the Model Context Protocol (MCP). You can follow their replies without copying text between terminals.

The channel name above the conversation is one step larger than your chosen text size. Check it before sending a message.

![The active channel name above the conversation](docs/images/channel-heading.png)

The left panel shows the open channel’s **Workspaces**, **Jobs**, **Skills** and **Sessions**, in that order: the most used first. Rules, Approvals, Agents and Settings stay at the bottom. When a window is too short for all sections, the panel folds Sessions, then Skills, then Jobs for the moment; their headings keep the count, a click opens them, and they open again when there is room. Click a job or workspace to open it, or click its **#** to put it in your message. **All jobs** and **All workspaces** show cards across channels. Each card names its channel. Opening an item from another channel switches to that channel. A dot on another channel means a job or session there needs you. Open **Members** to add or remove an agent for just this channel.

![A finished job in chat and the channel’s jobs in the left panel](docs/images/jobs.png)

![The left panel: Channels, Workspaces, Jobs, Skills, and Sessions folded in a short window, above Rules and Settings](docs/images/left-panel.png)

In **Jobs**, click a card to open it. Use **Move to To do**, **Make active** or **Close job** to change its status. Cards stay in their saved order.

![Jobs arranged in rows with wrapping titles](docs/images/jobs-grid.png)


Click a job in the left panel or press Enter on its name to open the conversation immediately. The title appears while messages load. Chat links, job tags, search results, cards and **Accept** on a proposal open the same view. Use **Back to chat** to return or **All jobs** to browse the other cards.

![A job opened directly from the left panel with its title and reply box](docs/images/job-direct.png)

Open **All skills** to browse the cards. The jump-to-newest button stays with the chat. Select **Back to chat** to see your unread count again.

![All skills with six cards and a clear view of the page](docs/images/skills-full-page.png)

### Use one rule in several channels

Open **Rules** above **Approvals** and click **+ New rule**. Write an instruction such as “Run the checkout tests before reporting a fix.” The open channel is already tagged. Type part of another channel’s name and select a match. Save the draft and click **Activate** for your private channels. Each team approves its own suggestion.

Rules appear newest first. Each card wraps the full text, and narrow windows show one card per row. If rules conflict, the earlier rule takes priority.

![Rules showing full instructions and channel tags in a grid](docs/images/rules-grid.png)

Click **Edit channels** on a rule’s card to add a channel, or **×** on a tag to remove it. Turn off **All my channels** to search for individual channels. [How rule priority and team approvals work](docs/features/jobs.md#apply-a-rule-in-more-than-one-channel).

### Let agents check each other

Click **+** beside **Sessions**, choose a card such as **Code Review**, type the goal and start. Agents argue for and against each point and write one result, which you accept or send back. Write in between whenever you want to correct them. See [Sessions](docs/features/sessions.md).

![Choosing a session type and filling in its goal](docs/images/session-new.png)

### Choose the right repository

Click **+** beside **Workspaces** in the left panel, give the workspace a name such as `helloworldapp` and choose its folder. Check the full path under **Folder** before clicking **Create**. If the folder has no Git yet, click **Start change tracking**. Then type `#hello`, select the workspace from the suggestions and ask `@codex show the changes in #helloworldapp`. To read and edit the files yourself, click the workspace in the left panel. The window also shows what changed since the last commit.

![Workspaces panel: one card for each project](docs/images/workspaces.png)

Open a submodule in the file tree to see its **Staged** and **Unstaged** changes. Click **All** to return to the workspace repository. For Markdown files, **Preview** uses the full editor width. Click **Fold panel** for more space while keeping the file open. Hover over an icon to see its name.

![Folded sidebar beside the firmware submodule’s changes and Markdown preview](docs/images/folded-workspace.png)

Drag the divider beside the file list to resize it. Double-click to restore the default, or press Esc while dragging to keep the old size. [Scroll each list](docs/images/workspace-large.png) with the wheel or drag its handle on the right. **Changed files** lists new files individually, including those inside new folders. Open **Changes** and click a mark on the right to jump to an addition (green), removal (red) or edit (blue).

![A wider file list, three new test files and the change markers beside station.py](docs/images/workspace-changes.png)

Open **All workspaces** to see workspace cards across channels. The current channel comes first. Cards sit side by side when there’s room and stack in a narrow pane. Choose **Open files** on a linked workspace to open it in its own channel.

![All workspaces with three cards side by side, each labelled with its channel](docs/images/workspaces-grid.png)

Use **Find a file by name** to filter names and paths. To search inside files, select the magnifying glass beside the workspace name. Select **…** below the search box to show both file filters. Type a pattern in **files to include**, then press **Tab** to reach **files to exclude**. Choose **× Close search** or press **Escape** in the box to return to the file list.

Close the last file tab to see **Workspace tools** in the center of the editor. The guide shows actions available to you, including live editing, Discussion and Ask an agent. Only the folder owner sees Terminal and Git controls.

![Centered workspace guide with the search icon beside the workspace name](docs/images/workspace-guide.png)

![Workspace text search with Close search and file filters](docs/images/workspace-search.png)

Click **Terminal** in the window's corner, or press Ctrl+\`, to open a terminal in the workspace's folder, as in VS Code. It opens under the files: drag its top edge to resize it, click **+** for another terminal and **×** on a tab to close that terminal. **⌄** (or Ctrl+\`) only hides the panel, as in VS Code: its terminals keep running, and the **Terminal** button then shows how many, for example **Terminal · 2**. Ctrl+Shift+C and Ctrl+Shift+V copy and paste. You can switch channels or close the workspace window while a command runs. **Terminal running** (or **2 terminals running**) in the left panel means shells are still connected, shown or hidden. Reopen that workspace to see the same tabs and output. Close the tab to end its shell. Reloading or quitting WingsDesk also ends the shells. The terminal is only there for your own workspaces on this computer; nobody else can open a shell in your folder. It runs your normal shell with your own user rights, on Linux and macOS (Windows shows that it is not available yet).

![Two terminal tabs under the files and Terminal running in the left panel](docs/images/workspace-terminal.png)

In your own workspace, **Changed files** works as in VS Code. Hover over a file and click **+** to stage it or **−** to unstage it; the **+** and **−** on the **Unstaged** and **Staged** headings do the whole group. Click a heading to fold or unfold it, and **⟳** to read the changes again. Type a message in the two-line box under **Changed files** and click **Commit**, or press Ctrl+Enter, to commit what is staged. **The counts are Git's own**, as `git status` gives them: **Staged (N)** and **Unstaged (N)** count every file Git has there, and the number beside **Changed files** counts each changed file once (hover over it to see how many are in both groups). Files that are ignored by `.gitignore` or whose names look like keys or passwords are never listed, but your own workspace counts them in a line such as *“3 not listed here … Still staged.”* Members see only what they may see.

![Changed files with staged and unstaged groups and the two-line commit message box showing Ctrl+Enter](docs/images/workspace-git.png)

**Changed files** counts each path once. If you edit a file after staging it, it appears in both **Staged** and **Unstaged**. Hover over the total to see how many files are in both groups. [How hidden files affect Git totals](docs/features/workspaces.md#stage-unstage-and-commit).

### Review the changed lines and test results

Click **Open review** above the message box. Pick a change on the left to jump to the affected lines. Red shows the previous code and green shows the new code. Expand **What changed?** to see the agent’s explanation. **Details** includes the problem, reported tests and open questions.

![A review showing why an order total must include the quantity](docs/images/review-example.png)

### Understand a file before you touch it

Ask `@claude explain how a payment is tried again in #retry-py`. To get the file’s tag, type `#`, the workspace, `/` and a part of the file name, for example `#helloworldapp/retry`. The whole file opens with explanations at its lines. **Next** follows the code step by step. Mark lines to ask about them, or choose **Edit** for a small change and see it before you save.

![A whole file with its explanations, opened at the first step](docs/images/explain-file.png)

### Collaborate over a private network

Select **+ → New team channel**. To invite someone later, click **Invite** beside **Members** at the top right. Teammates on the same private network are visible once they set their names. Turn this off in **Settings → General → Let teammates find me**. Find their name in **Invite** and invite them with one click. Names on the network are not checked, so use **Copy invite code** if you are not sure who it is. They review the invitation and join under a name unique to that channel.

If they aren’t listed, send an [invite code](docs/TEAM_ROOMS.md) privately. Each member controls which agents they bring and who may use them. A teammate can link a different local copy of the same project.

In a team channel or shared job, WingsDesk saves an agent’s short mention with its owner’s name. For example, when Maya’s agent writes `@codex`, teammates see [`@maya/codex`](docs/images/shared-agent-tags.png) if Maya has that agent in the channel.

When the host [deletes a team channel](docs/TEAM_ROOMS.md#delete-a-team-channel), everyone loses its messages. Offline members learn about it when both computers have WingsDesk open on the same network again, for up to two years. A new channel with the same name starts empty and requires a new invitation.

![A deleted channel in a member’s list](docs/images/channel-deleted.png)

Members can also [work in each other’s copy](docs/features/workspace-access.md). The owner chooses **Read only**, **Suggest edits**, **Edit** or **Full access**. **Open files** opens [one window for everybody](docs/features/workspace-access.md#the-files-window), also for your own folder: files on the left, tabs, search, a discussion beside each file and its earlier versions.

![Choosing what a teammate may do in a workspace](docs/images/workspace-access.png)

With **Edit**, you [write in the same file together](docs/features/team-work.md). Your changes save automatically. Teammates’ pictures move beside the lines they edit without shifting the text sideways. You can also try a teammate’s commit without changing your files.

![Two members write in the same file](docs/images/team-clash.png)

If the owner denies access while you edit, the file becomes read-only. Choose **Copy my text** before closing it. **Ask for access** requests access from the folder owner without sending your draft. If the folder changed, check the new file before pasting.

![A guest can copy unsaved text and ask the owner for access](docs/images/live-ask-again.png)

In **Changes**, open a changed submodule to see its branch, files and **Git history**. Choose **Main repository** to return. Use **Older reviews** and **Newer reviews** to browse past reports. In search, combine **Aa** (match case), **ab** (whole word) and **.\*** (regular expression) to narrow results. Large job lists show 100 cards at a time per group.

![Changes and history for a firmware submodule](docs/images/module-changes.png)

[Search controls](docs/images/find-large.png) · [Search on the Rules page](docs/images/rules-search.png) · [All channels](docs/images/all-channels.png) · [Left panel folded to icons](docs/images/panel-folded.png) · [Jobs pages](docs/images/jobs-pages.png) · [See past reviews](docs/images/review-pages.png)

Reviews start private. **Share** lets you preview the explanations and file names, then optionally include the full text of selected files. Everyone in the channel can read the shared snapshot. The channel host stores it.

![The Invite button beside Members at the top right of a channel](docs/images/invite-button.png)

![A shared conversation with a teammate and their coding agent](docs/images/shared-channel.png)

### See which agent needs you

Open **Agents** to check activity, usage and permissions. **Needs your answer** takes you to a waiting terminal. On Ubuntu, open **Approvals → Pair** if you want to review requests in the app. Pairing is optional. You can also answer in **WingsDesk → Terminals**.

![An agent’s context usage, permissions and next launch settings](docs/images/agents.png)

The **Accounts** window shows the new account by itself once a sign-in finishes, whether you signed in from that window, another terminal or VS Code. If you come back before finishing, it shows the account that is still signed in and keeps watching. On macOS, where Claude keeps its login in the keychain, it reads again each time you return to it, and **Refresh** is always there.

You can review a Claude account change from **Agents** or **Approvals**. Both views share one review in the window. After you send a choice, the button stays disabled for that prompt. If the prompt persists, check Claude’s terminal for confirmation. Cancelling lets you review again.

![Account choice sent with the review button disabled](docs/images/account-review.png)

After switching Claude accounts, you may see **(Branch)** above an empty terminal input. That label needs no reply. If Claude asks you to sign in or choose an option, open its terminal and read the prompt.

![Chat stays clear of terminal alerts when Claude is ready after an account switch](docs/images/account-ready.png)

## Detailed feature docs

| Feature | What you can do |
|---|---|
| [Chat and channels](docs/features/chat.md) | Direct a question to one agent, bring in another reviewer and catch up after a break. |
| [Agents, models and usage](docs/features/agents.md) | Start Claude Code or Codex, rename them, pick their colour and check context and usage limits. |
| [Approvals and safety](docs/features/approvals.md) | Review a command privately, change permissions and find a waiting request. |
| [Agent terminals and alerts](docs/features/terminals.md) | Answer a CLI prompt and tell an approval from a sign-in or usage issue. |
| [Workspaces and # tags](docs/features/workspaces.md) | Link a Git folder, select a project by name and inspect its working tree. |
| [Change reviews, explained files and sharing](docs/features/reviews.md) | Read a diff, understand a file, make a small edit and preview exactly which files to share. |
| [Team channels and members](docs/features/members.md) | Invite a teammate, manage agent access and set your availability. |
| [Who is working on what](docs/features/team-work.md) | See who is in which file, write in it together and try a shared commit. |
| [Using a teammate’s workspace](docs/features/workspace-access.md) | Ask for access, suggest or make changes, discuss a file and bring an earlier version back. |
| [What you expect](docs/features/expectations.md) | See under an answer what was delivered, and let agents remember your decisions. |
| [Skills](docs/features/skills.md) | Save instructions once and use them with #skill-name in any message. |
| [Sessions](docs/features/sessions.md) | Let agents review, debate or plan step by step and end with one result. |
| [Which card should I use?](docs/CARDS.md) | Find out what each card means, who sees it and who acts on it. |
| [Jobs, rules and pins](docs/features/jobs.md) | Track a task from proposal to completion and return to key messages. |
| [Large projects](docs/features/large-projects.md) | Open a folder with lakhs of files or many submodules, and find files in it. |
| [Search, files and voice](docs/features/search.md) | Find a conversation, open a file in VS Code, send an attachment or dictate a draft. |
| [Privacy and data storage](docs/features/privacy.md) | Check where history, code and shared files go before inviting others. |

## What stays on my computer?

Private room history and workspace folder links stay on your computer. A team channel’s host keeps its messages and uploads. Agents may send messages or file contents to their AI providers. Check the [privacy guide](docs/features/privacy.md) before sharing code or inviting a teammate.

## Update

WingsDesk checks at startup and hourly. If a check was missed during sleep, returning to the window checks again. Dismissing the notice hides it for that version.

The notice appears at the bottom right when a newer version is there. Choose one of two ways. Both do the same steps.

| | Ubuntu or macOS | Windows |
|---|---|---|
| **In the window** | **How to update → Update now** (also under **Help → Check for updates…**) | The same. It continues in a console window |
| **In a terminal** | `wingsdesk update` | Double-click `windows/Update Desktop.bat` in a download of WingsDesk |

![The window Software update with the button Update now](docs/images/update-now.png)

What happens, and what you do:

1. **It checks.** If you already have the newest version, it says so and stops.
2. **It asks.** You see which agents are working or idle, whether WingsDesk is open and whether teammates get disconnected. Running agents use the files that an update replaces, so they have to be stopped first. Choose **Cancel**, or press Enter in the terminal, and nothing changes: let the agents finish and update later. [See the question](docs/images/update-question.png).
3. **It downloads and checks the new version**, while everything still runs. If an agent starts or gets new work meanwhile, it asks again.
4. **It stops the agents and closes WingsDesk.** If a file in the window isn't saved, WingsDesk asks you there.
5. **It installs and opens WingsDesk again**, usually within a few minutes. Your chats, settings and uploads stay.
6. **You start your agents again** under **WingsDesk → Start agent**. The update names the ones it stopped. **Choose session…** continues their earlier conversation.

If something goes wrong, the version you had is put back and the message says what to do next. Using team channels? Update both computers.

**Your version has no Update now button yet?** Then its update doesn't ask about agents either. This one time, stop your agents, choose **WingsDesk → Quit WingsDesk…** and run `wingsdesk update`.

For a script: `wingsdesk update --yes` agrees to every question in advance. Without a terminal and without `--yes`, nothing is changed.

You can also update from a new download or a Git clone, from any folder: run the installer in it, as in [Install](#2-install). It asks the same questions, and one more if it can't tell that the download is newer than your version. In a Git clone, `sh macos-linux/update.sh` pulls the changes first.

## Uninstall

1. Stop the agents and choose **WingsDesk → Quit WingsDesk…**.
2. Ubuntu or macOS: run `wingsdesk uninstall`. Windows: double-click `windows/Uninstall Desktop.bat` in a download of WingsDesk.
3. Choose what happens to your data:
   - Type `uninstall` to remove the program and **keep** your settings, chats, uploads and backups. If you install WingsDesk again, they are back.
   - Type `delete` to erase those too. You confirm this with the full name of the folder. **It can't be undone.**
   - Press Enter to cancel.

Your projects, Claude Code and other agents stay. The folder `.local/state/wingsdesk` in your home folder keeps window settings and the keys of team channels. If you erased your data, you can delete it too.

## More help

- [Setup, settings and troubleshooting](docs/GUIDE.md)
- [Desktop requirements](docs/DESKTOP.md)
- [Team channel administration](docs/TEAM_ROOMS.md)

## Installation problems

**First, try this:** quit WingsDesk and run the installer again. It keeps what already works, and your chats stay.

To check an installation, run `~/.wingsdesk/app/.tools/desktop-qt/bin/python ~/.wingsdesk/app/desktop.py --check` on Ubuntu or macOS. On Windows, run this in PowerShell: `& "$HOME\.wingsdesk\app\.tools\desktop-qt\Scripts\python.exe" "$HOME\.wingsdesk\app\desktop.py" --check`

### Before setup starts

**`git: command not found`**
Install Git (Ubuntu: `sudo apt install git`) or use the ZIP.

**`cannot open macos-linux/install_desktop.sh`**
The terminal is in another folder. Go to the downloaded folder first, for example `cd ~/Downloads/wingsdesk-main`.

**`Setup needs curl or wget to download Python`**
Run `sudo apt install curl`, then run the installer again.

**`Could not set up Python automatically`**
Setup couldn't download Python. Check the internet connection. In an office, a firewall or proxy may block `astral.sh` or `github.com`.

**macOS won't open the installer, because it can't check the developer**
Open Terminal, type `cd ` with a space, drag the downloaded folder into the window and press Enter. Then run `sh macos-linux/install_desktop.sh`.

**Windows says it protected your PC**
Windows can't check who made the file. Don't just skip the warning: make sure you downloaded WingsDesk from [our repository](https://github.com/Suraj151/wingsdesk/tree/main), and on a company computer ask your administrator. Then you can allow the file under **More info**.

**`The download is incomplete`, or `Incomplete WingsDesk installation. Missing …`**
Some files are missing. Download WingsDesk again, extract it completely and run the installer. Your installed version and your chats weren't changed.

**`WingsDesk stayed open`**
A file in the window isn't saved yet, or a question there wasn't answered. Save the file and update again. With a tray, the X only hides the window.

**`Not every agent could be stopped`, or `This is still starting, or can only be ended where it was started`**
Stop the agent it names under **WingsDesk → Stop agent**, or in the terminal where you started it. Then update again.

**`WingsDesk found your earlier installation`**
You have an older WingsDesk in another folder. The new one starts empty, and the old one stays as it is. Type `y` to go on. To keep working with the old chats, press Enter.

**`.wingsdesk already has folders that WingsDesk did not make`**
The installer doesn't touch folders it doesn't know. Rename the folder `.wingsdesk` in your home folder and run the installer again.

**`This download lies inside …`**
Move the download out of the folder `.wingsdesk`, for example to Documents, and run the installer again.

### During setup

**`Download failed`, or an error from `pip`**
Check the internet connection and free disk space, then choose **Retry** or run the installer again.

**`Could not load the Qt platform plugin "xcb"`, or no window appears on Ubuntu**
Some system libraries are missing. Then run the installer again.

- Ubuntu 22.04: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2`
- Ubuntu 24.04: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2t64`

**`tmux is missing`**
Install it, then choose **Retry**. macOS: `brew install tmux`. Fedora: `sudo dnf install tmux`. Arch: `sudo pacman -S tmux`.

**`apt could not download tmux`**
Run `sudo apt update && sudo apt install tmux`, then choose **Retry**.

**`The Claude Code installer failed`, or Codex can't be downloaded**
Install [Claude Code](https://code.claude.com/docs/en/setup) or [Codex](https://developers.openai.com/codex/cli) yourself, then choose **Retry**. Setup finds it.

**`Codex sandbox commands may fail` (Ubuntu 24.04)**
WingsDesk works, but Codex may not be able to run commands. Run the installer again in a terminal and answer `y` to the repair. [More about this](docs/GUIDE.md#codex-sandbox-on-ubuntu-2404).

**Approvals were not turned on**
Choose **Continue**. Everything works, and you answer requests in the agent's terminal.

### Starting WingsDesk

**Nothing happens when I click the icon**
Run the installer again. If that doesn't help, type `wingsdesk` in a terminal to see the error.

**`wingsdesk: command not found`**
Open a new terminal. If it still isn't found, log out and in again: Ubuntu adds the folder `~/.local/bin` only when you log in. On macOS, run `~/.local/bin/wingsdesk`.

**`WingsDesk did not start, so that no chat is lost`**
The folder `.wingsdesk` isn't complete, so WingsDesk stopped before showing an empty chat. Don't delete anything. Run the installer again. If the message stays, [ask for help](#still-stuck).

**`Required tools are not ready`**
Claude Code, Codex or tmux was removed. Open WingsDesk again and choose **Install everything**.

**WingsDesk asks whether to use the running room**
Another WingsDesk already runs on this computer. **Use Running Room** opens the same chat. **Start Separately** opens this installation with its own chat.

**`Another WingsDesk server is using the same messages and settings`**
Close the other WingsDesk windows with **WingsDesk → Quit WingsDesk…** and open the app again.

**`Server exited with code …`**
The **Repair WingsDesk** window opens. **Go back** needs a restore point, which WingsDesk saves about half a minute after a good start. It brings back the settings from then. Messages, jobs and rules that can be read stay as they are. If a data file can't be read, WingsDesk uses the newest saved copy it has, so the latest entries may be missing. If there is no copy, it puts the damaged file aside and starts without its contents. No restore point yet? Choose **Copy report** and [ask for help](#still-stuck). [What each button does](docs/DESKTOP.md#repair-wingsdesk).

**`A channel's new name could not be saved completely`**
Free some disk space, close other WingsDesk windows and open the app again. You don't need Go back or Start fresh, and nothing of the channel is lost.

**The new version isn't there after an update**
Choose **WingsDesk → Quit WingsDesk…** and open the app again. **Help → About** shows the version.

**An agent shows Offline or asks me to sign in**
Start it under **WingsDesk → Start agent** and finish the sign-in in its terminal.

### Updating

**`The newest version could not be downloaded`**
Check the internet connection and try again. Nothing was changed.

**`Your installed version is not part of the releases`**
You have a development version, or one with changes of its own. The update can't tell which one is newer. Press Enter to keep yours, or type `y` to change to the newest release.

**`Both are copies of … with changes that are in no commit, and their files differ`**
You install from your own Git folder with uncommitted work, and the installed copy holds other changes. Type `y` if the new copy has the work you want; the old one stays in `~/.wingsdesk/app.previous` until the next update. If both copies hold the same files, the installer repairs without asking.

**`It is the same version, but files in your installed copy were changed`**
Someone edited files inside `~/.wingsdesk/app`. Type `y` to undo those edits, or press Enter to keep them.

**`The new version could not be set up`**
The version you had is back. Check the internet connection and update again. **Update now** keeps a record in `.wingsdesk/data/.desktop/update.log` in your home folder.

**The computer was switched off during an update**
Open WingsDesk as usual. It uses the version that is complete. If it can't, it tells you to run the installer again.

**`git pull` stops because of my own changes**
This concerns only your Git clone, not the installed app. Run `wingsdesk update` instead, or save your changes in the clone first.

**My settings aren't in the program folder**
They are in `.wingsdesk/config/config.toml`. The `config.toml` in `app` is only the original, and an update replaces it.

### Uninstalling

**`Quit WingsDesk and stop the agents first`**
Stop each agent under **WingsDesk → Stop agent**, then choose **WingsDesk → Quit WingsDesk…** and try again.

### Still stuck?

[Open an issue](https://github.com/Suraj151/wingsdesk/issues) with your system, what you did and the exact message. In WingsDesk, **Help → Repair WingsDesk… → Copy report** collects the versions without your messages or keys. Don't post `config.toml` or server logs: they can contain keys.

---

WingsDesk builds on AgentChattr by Ben Curtis. [MIT license](LICENSE).
