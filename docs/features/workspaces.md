# Workspaces and # tags

A channel can discuss several repositories. A workspace gives one project a stable tag while each member chooses a local folder.

## Reviewing a submodule

In the local Changes panel, select a changed submodule to see its branch and files. Expand **Git history** for commits in that repository. Use **Main repository** to return. On large lists, **Show more files** expands the current page. **Next files** and **Previous files** switch pages.

![A firmware submodule with Git history expanded](../images/module-changes.png)

## How to use it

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

## Limits and details

Among your own workspaces each name and each folder is used once, in all channels. **Unlink** makes both free again.

**Large folders.** A workspace can be as large as your project, for example a repository with many Git submodules. WingsDesk never reads the whole folder at once: the files window lists the top folder, then each folder when you open it. Git is asked for changes in the background, inside a submodule by that submodule, so a large project opens at once. See [the files window](workspace-access.md#the-files-window).

A selected reference carries an ID. An exact workspace name also works. If several workspaces exist, specify one. A private channel can also suggest jobs, rules and channels. Team channels offer workspace tags.

**Git status and commit draft** shows counts, locally known tracking status and an editable draft based on staged file names. Copy it into your Git tool if useful. Viewing changes does not fetch, stage or commit. The folder can contain edits by several people and agents.

**Change folder…**, **Unlink** and **Rename…** are under **More** on the card. **Unlink** removes the local association and leaves the files intact. **Rename…** changes the name. The **×** in the card’s top right corner takes the workspace out of the list; it asks first. Neither touches your files. In a private channel you can do this with every workspace. In a team channel the host can always do it, a member only while nobody else has linked a copy. A removed workspace can’t be opened any more, and a new one with the same name starts fresh. **WingsDesk → New window…** creates a separate project room with its own history and terminals.

## Troubleshooting

- **View changes is missing.** The folder has no change tracking yet. Click **Start change tracking** on the card under **All workspaces**.
- **This folder already belongs to your workspace.** Use that workspace, or unlink it first.
- **Choose the project’s folder on this computer.** Nobody has connected a folder that you can ask for. Choose your own copy of the project.
- **Ask to use** stands beside a teammate’s copy. You don’t need a folder of your own for it: [ask for access](workspace-access.md). If you have the same project on your computer too and want to work in your own files, click **New workspace…**, use the same name and choose your folder. The channel then lists both copies, for example **suraj/shop** and **asha/shop**. Nothing is copied or synced.
- **Changed marks come late or not at all.** In a very large repository Git may need longer than a few seconds. The files are listed without marks then, and the marks come with the next refresh.
- **No changes.** Verify the chosen folder is inside the intended working tree. Check whether the changes were already committed.
- **Wrong project.** Use **More → Change folder…** and request a fresh review. Old reviews are tied to their original folder.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Change reviews and sharing](reviews.md)
