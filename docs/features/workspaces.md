# Workspaces and # tags

A channel can discuss several repositories. A workspace gives one project a stable tag while each member chooses a local folder.

## Get started

1. In the left panel click **+** beside **Workspaces**. Fill in both fields of **New workspace**:
   - **Name**, such as `helloworldapp`. Start with a letter and use up to 40 letters, digits, underscores or hyphens.
   - **Folder**. Click **Choose folder…** and select your project. Check the full path under **Folder**. If two folders share a name, use **Change…** to pick the right one before creating the workspace. **New folder…** in that window asks for a name and creates an empty one. For a folder whose name starts with a dot, tick **Show hidden folders** or type its path.
2. Click **Create**. To read and edit the files, click the workspace’s name in the left panel. [The files window](workspace-access.md#the-files-window) opens with search, changes, discussions and earlier versions. A Markdown file also has **Preview**. If somebody waits for your answer, or if the workspace has no folder yet, its card opens instead.
   - **All workspaces** shows one card for each workspace of all your channels, those of the open channel first. **Open files** there opens the same window, in the channel the workspace belongs to.
   - If the folder doesn’t use Git yet, the card offers **Start change tracking**. This turns on Git in the folder. Your files stay as they are and nothing is committed.
   - **More** on the card has what is needed less often: sharing a commit, the folder, and **View changes** with the Git status and a commit draft. Click **Refresh** above the changed files to update them. In your desktop window the card shows the full path of the folder. Team channels show only its name.
   - **← Back to chat** or Esc brings the chat back. The two icons in the top right corner work as on a window: the first one shows the page beside the chat or at full width, **×** closes it. Pull the line between them to share the room as you like.
3. Not sure what to write? Open a file, select some lines and click **Ask an agent**. The file and the lines appear in the message box with the right # tag. Write your question and press **Send**. In **View changes**, **Explain this file** stands beside the name of an open file.
4. Or write it yourself: in chat type `@codex show the changes in #hello`. Pick **Workspace · helloworldapp** from the filtered list. The label distinguishes a workspace from a job, rule or channel with the same name. The list shows workspaces first, then jobs, rules and channels.
5. To name a file or folder, write it like a path: `@claude explain #helloworldapp/src/cart.py`. After each **/** the list shows that folder, folders first. Choose a folder with the arrow keys and **Enter**, or click it, to go inside; **Use this folder** takes the folder itself. A Git submodule opens like any other folder. A few letters also find files further down. If you know the path, type it to the end and go on writing: it becomes a tag by itself. Files never appear without a workspace in front, and files that look like keys or passwords are never listed.
6. Send the request and open the [review](reviews.md). On a teammate’s computer, link their own copy to the same workspace name.

![A workspace card and an opened file](../images/workspace-ask.png)

![The picker distinguishes a workspace and channel with the same name](../images/tag-picker.png)

Click a suggestion or move with the arrow keys and press **Enter**. **Tab** accepts a suggestion. **Escape** closes the list. Enter without a highlighted suggestion sends the message. Plain text and pasted names stay plain until you select an entry.

![Two workspace cards showing a folder without change tracking and a Git project](../images/workspaces.png)

Open **All workspaces** to see workspace cards across channels. The current channel comes first. Cards sit side by side when there’s room and stack in a narrow pane. Choose **Open files** on a linked workspace to open it in its own channel.

![All workspaces with three cards side by side, each labelled with its channel](../images/workspaces-grid.png)

Use **Find a file by name** to filter names and paths. To search inside files, select the magnifying glass beside the workspace name. Select **…** below the search box to include or exclude files. Choose **× Close search** or press **Escape** in the box to return to the file list.

Close the last file tab to see **Workspace tools** in the center of the editor. The guide shows actions available to you, including live editing, Discussion and Ask an agent. The owner can open a local terminal. Teammates can ask for terminal access and then use the same terminal for the approved time.

![Workspace tools showing how to tag a workspace in any channel and search its files](../images/workspace-guide.png)

## Use one folder in several channels

You can tag your workspace in any channel. Each channel has its own access settings, and all channels use the same files.

1. Open **All workspaces** and find the card of your workspace. Beside its name are the channels that use it. Click one to open the workspace in that channel.
2. Click **Edit channels**. Type part of a channel name in **Find a channel…** and pick it from the list, as on the [Rules page](jobs.md#apply-a-rule-in-more-than-one-channel). Click **×** on a channel to take it out.
3. Click **Save**. If you took a channel out, the card asks first: click **Confirm removal**. While it saves, the button shows a spinning ring and the card says, for example, **Adding to #study…** or **Removing from #launch…**; it can't be sent twice. **×** in place of **Edit channels**, or Esc, closes the field without saving.

The workspace then appears in each chosen channel’s left panel, and its # tag works there. A card with many channels shows the first three and, for example, **+206 channels** for the rest. With more than 200 channels, **Edit channels** lists them one per line in a box that scrolls; type in **Find a channel…** to add one.

![A workspace card with its channel field open and three channels](../images/workspace-channels.png)

![Save with a spinning ring and Adding to #study… while the server answers](../images/workspace-channels-saving.png)

**Each channel has its own access.** Who may read or edit your files is decided per channel. Giving Ben **Edit** in #recipes gives him nothing in #shop. A channel you add starts with nobody allowed: members ask, and you choose, as in [Using a teammate’s workspace](workspace-access.md).

**Taking a channel out keeps the history.** Members of that channel can no longer open the files, and their access ends. A file window of that channel that is open closes with **Access removed from #launch.**, for you and for them. If text in it isn’t saved yet, the window stays open with that message, so the text can be copied with **Copy my text**. Versions, discussions, suggestions and marks are kept. If you add the channel again later, they come back, but nobody’s access does: members ask again and you allow them again.

![Access removed from #launch after the workspace was taken out of that channel](../images/workspace-access-removed.png)

A workspace has to stay in at least one channel. To take it out of the last one, use **×** in the card’s top right corner, which removes the workspace.

**Team channels.** You can add a team channel you host or one you joined. Its members then see your copy under the workspace, for example **maya/recipe-site**, and can ask for access there.

**Only your own folders.** **Edit channels** appears only on workspaces whose folder is on your computer. A teammate’s copy that you can open stays in its own channel; only its owner can use it elsewhere.

## Reviewing a submodule

Select a submodule in the file tree. For a folder named `firmware`, **Changes in firmware** lists its changed files. Choose **All** to return to the whole workspace.

## Stage, unstage and commit

In a Git workspace, **Changed files** works like VS Code Source Control. With **Edit** or **Full access**, you can stage and unstage visible files in the owner’s working copy. Everyone using that copy sees the change. Read-only access and edits awaiting prior review leave the index controls hidden.

![A teammate’s staged and unstaged files on the left, editor in the middle and numbered chat on the right](../images/workspace-shared-index.png)

- Hover over a file and click **+** to stage it, or **−** under **Staged** to unstage it.
- **+** on the **Unstaged** heading stages every file of the group; **−** on **Staged** unstages them all.
- Click **Staged** or **Unstaged** to fold or unfold that group. The window remembers it.
- **⟳** beside the count reads the changes again, for example after work in another editor or terminal.
- To copy lines from any view of changes, drag over them and press **Ctrl+C** (**⌘C** on a Mac). Line numbers and the + and − signs are left out.
- The message box starts with two lines so the keyboard shortcut stays visible. Drag the bottom corner to make it taller. **Commit** stays one line high and moves below the box in narrow panes.
- Write a message in the box under **Changed files** and click **Commit**, or press Ctrl+Enter. Commit is off until something is staged and the message is not empty. What is not staged stays as it is.
- The counts are Git's own: **Staged (N)** and **Unstaged (N)** count every file there, and the number beside **Changed files** counts each file once. In your own workspace, totals include protected paths such as `.env`, even when their names are hidden.
- Quick clicks are done one after the other, in the order you made them.
- If the files changed meanwhile, for example in a terminal, nothing is done: the window says so and shows the list as it is now. Check it and click again.
- Both apps need to support shared staging. Controls appear when the complete list is available. Only the owner and a teammate with [Full system access](workspace-access.md#full-system-access) can commit from the explorer; that commit has the owner’s Git identity. Another teammate needs a separately approved [terminal session](workspace-access.md#terminal-sessions) to commit or push from that computer.

![Changed files with staged and unstaged groups and the two-line commit message box showing Ctrl+Enter](../images/workspace-git.png)

**Changed files** counts each path once. If you edit a file after staging it, it appears in both **Staged** and **Unstaged**. Hover over the total to see how many files are in both groups.

Click the file under **Staged** to compare the last commit with the staged version. Click the same file under **Unstaged** to compare the staged version with the working file. Switching groups updates the comparison in the same tab.

| Staged | Unstaged |
| --- | --- |
| ![Last commit compared with the staged file](../images/workspace-staged.png) | ![Staged file compared with the working file](../images/workspace-unstaged.png) |

In your own workspace, Explorer shows project files and folders that start with a dot, such as `.gitignore`. Git-ignored names appear dimmed in Explorer, file filters, search results and the `#` menu. High contrast uses italics to distinguish them. Teammates see dot files only when Git tracks them. For example, a tracked `.github/workflows/build.yml` appears in Explorer, while an untracked file beside it stays hidden. The same rule applies to team summaries and folder transfers. Both copies must track a dot file to sync it. Git-ignored files stay hidden from teammates. Protected names such as `.env` stay hidden from the owner’s list too.

In this example, Git ignores `src/sensors.h`. You can still open it in your own workspace.

| Default theme | Light theme |
| --- | --- |
| ![Explorer with sensors.h dimmed](../images/workspace-ignored-default.png) | ![Explorer with sensors.h dimmed in the light theme](../images/workspace-ignored-light.png) |

Refreshing the workspace keeps the current view open, including **Discussion**. Select the file in Explorer to return to **File**.

In your own Git workspace, a group can include files the workspace hides. Hover over the “not listed here” row for details. Review hidden staged files with `git status` in **Terminal** before committing. WingsDesk blocks a commit that would include files outside the list. Members see only the files they can access.

![Six changed files with four staged, including three hidden, and two unstaged](../images/workspace-git-counts.png)

## Terminal in the workspace

Open your workspace's window and click **Terminal** in its corner, or press Ctrl+\`. A shell starts in the workspace's folder, as in VS Code's integrated terminal.

- The panel opens under the files. Drag its top edge, or focus it and use the arrow keys, to resize it; double-click the edge to reset the height.
- **+** opens another terminal as a tab; **×** on a tab ends that shell. The arrow keys move between tabs and Delete closes one.
- Ctrl+Shift+C copies the selection and Ctrl+Shift+V pastes. Ctrl+\` hides and shows the panel.
- Switch channels or close the workspace window while a command runs. Reopen the same workspace to see the same tabs and output. If you hid the panel, click **Terminal** to show it again.
- **Terminal running** (or **2 terminals running**) beside a workspace means shells are still connected, even with the panel hidden. **⌄** or Ctrl+` only hides the panel; × on a tab ends that terminal. Check its output to see whether your command finished.
- Close a terminal tab to end that shell. Reloading or quitting WingsDesk or losing the terminal connection also ends the shell. You can keep up to 16 terminals open across workspaces.
- It works on Linux and macOS; on Windows the panel says the terminal is not available yet.
- The shell is your normal login shell with your normal user rights: it can do whatever you can do in a terminal of your own, no more and no less.
- Your local terminal tabs stay private. A teammate gets shells in your workspace only after you approve a [terminal access request](workspace-access.md#terminal-sessions) for the named person, and only for the time you chose. They then use this same panel in their window of your workspace.
- When a shell ends, its tab says so; press **+** for a new one.

![Two terminal tabs under the files and Terminal running in the left panel](../images/workspace-terminal.png)

## Limits and details

Among your own workspaces each name and each folder is used once, in all channels. To have the same folder in another channel, add that channel with **Edit channels** on its card (see [Use one folder in several channels](#use-one-folder-in-several-channels)). **Unlink** makes the name and the folder free again.

**Large folders.** A workspace can be as large as your project, for example a repository with many Git submodules. WingsDesk never reads the whole folder at once: the files window lists the top folder, then each folder when you open it. Git is asked for changes in the background, inside a submodule by that submodule, so a large project opens at once. See [the files window](workspace-access.md#the-files-window).

A selected reference carries an ID. An exact workspace name also works. If several workspaces exist, specify one. A private channel can also suggest jobs, rules and channels. Team channels offer workspace tags.

**Git status and commit draft** shows counts, locally known tracking status and an editable draft based on staged file names. Copy it into your Git tool if useful. Viewing changes does not fetch, stage or commit. The folder can contain edits by several people and agents.

**Change folder…**, **Unlink** and **Rename…** are under **More** on the card. **Unlink** removes the local association and leaves the files intact. **Rename…** changes the name. The **×** in the card’s top right corner takes the workspace out of the list; it asks first. Neither touches your files. In a private channel you can do this with every workspace. In a team channel the host can always do it, a member only while nobody else has linked a copy. A removed workspace can’t be opened any more, and a new one with the same name starts fresh. **WingsDesk → New window…** creates a separate project room with its own history and terminals.

If a name is already taken, WingsDesk keeps the original name. The message stays visible when the list refreshes in the background and clears when you switch channels.

![A duplicate workspace name leaves the original card intact](../images/workspace-rename-refused.png)

## Troubleshooting

- **View changes is missing.** The folder has no change tracking yet. Click **Start change tracking** on the card under **All workspaces**.
- **This folder already belongs to your workspace.** Use that workspace, or unlink it first.
- **Choose the project’s folder on this computer.** Nobody has connected a folder that you can ask for. Choose your own copy of the project.
- **Ask for access** stands beside a teammate’s copy. You don’t need a folder of your own for it: [ask for access](workspace-access.md). If you have the same project on your computer too and want to work in your own files, click **New workspace…**, use the same name and choose your folder. The channel then lists both copies, for example **suraj/shop** and **asha/shop**. Nothing is copied or synced.
- **Changed marks come late or not at all.** In a very large repository Git may need longer than a few seconds. The files are listed without marks then, and the marks come with the next refresh.
- **No changes.** Verify the chosen folder is inside the intended working tree. Check whether the changes were already committed.
- **Wrong project.** Use **More → Change folder…** and request a fresh review. Old reviews are tied to their original folder.

[File changes with change marks beside the scroll bar](../images/workspace-changes.png)

[All feature guides](../../README.md#feature-docs) · [Next guide · Change reviews and sharing](reviews.md)
