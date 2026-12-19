# Workspaces and # tags

A channel can discuss several repositories. A workspace gives one project a stable tag while each member chooses a local folder.

## How to use it

1. In the left panel click **+** beside **Workspaces**. Fill in both fields of **New workspace**:
   - **Name**, such as `helloworldapp`. Start with a letter and use up to 40 letters, digits, underscores or hyphens.
   - **Folder**. Click **Choose folder…** and select your project. **New folder…** in that window asks for a name and creates an empty one. For a folder whose name starts with a dot, tick **Show hidden folders** or type its path.
2. Click **Create**. Each workspace has its own card. If the folder already uses Git, click **View changes**; **Refresh** at the top reads the folder again. If not, the buttons stay grey and the missing step stands beside them: **Start change tracking**. This turns on Git in the folder. Your files stay as they are and nothing is committed. The workspace, its files and past reviews stand on the left, and the chosen file uses the whole height on the right. The card shows the full path of the folder, only in WingsDesk’s own window on your computer. **← Back to chat** or Esc brings the chat back. The two icons in the top right corner work as on a window: the first one shows the page beside the chat or at full width, **×** closes it. Pull the line between them to share the room as you like.
3. Not sure what to write? Under **Ask an agent** click **Show me the changes**, **Review the changes** or **Explain a file**. The question appears in the message box with the right # tag. Change it if you like and press **Send**. With a file open, **Explain this file** stands beside its name.
4. Or write it yourself: in chat type `@codex show the changes in #hello`. Pick **Workspace · helloworldapp** from the filtered list. The label distinguishes a workspace from a job, rule or channel with the same name. The list shows workspaces first, then jobs, rules and channels.
5. To name a file or folder, write it like a path: `@claude explain #helloworldapp/src/cart.py`. After each **/** the list shows that folder, folders first. Choose a folder with the arrow keys and **Enter**, or click it, to go inside; **Use this folder** takes the folder itself. A few letters also find files further down. If you know the path, type it to the end and go on writing: it becomes a tag by itself. Files never appear without a workspace in front, and files that look like keys or passwords are never listed.
6. Send the request and open the [review](reviews.md). On a teammate’s computer, link their own copy to the same workspace name.

![A workspace card with ready questions, and an opened file](../images/workspace-ask.png)

![The picker distinguishes a workspace and channel with the same name](../images/tag-picker.png)

Click a suggestion or move with the arrow keys and press **Enter**. **Tab** accepts a suggestion. **Escape** closes the list. Enter without a highlighted suggestion sends the message. Plain text and pasted names stay plain until you select an entry.

![A folder without change tracking, a project with Git, and the changes of the chosen one](../images/workspaces.png)

## Limits and details

Among your own workspaces each name and each folder is used once, in all channels. **Unlink** makes both free again.

A selected reference carries an ID. An exact workspace name also works. If several workspaces exist, specify one. A private channel can also suggest jobs, rules and channels. Shared channels offer workspace tags.

**Git status and commit draft** shows counts, locally known tracking status and an editable draft based on staged file names. Copy it into your Git tool if useful. Viewing changes does not fetch, stage or commit. The folder can contain edits by several people and agents.

**Unlink** removes the local association and leaves the files intact. **Rename…** changes the name. The **×** in the card’s top right corner takes the workspace out of the list; it asks first. Neither touches your files. In a private channel you can do this with every workspace. In a shared channel the host can always do it, a member only while nobody else has linked a copy. A removed workspace can’t be opened any more, and a new one with the same name starts fresh. **WingsDesk → New window…** creates a separate project room with its own history and terminals.

## Troubleshooting

- **The buttons are grey.** The folder has no change tracking yet. Click **Start change tracking** on the card.
- **This folder already belongs to your workspace.** Use that workspace, or unlink it first.
- **Choose the project’s folder on this computer.** A teammate created this workspace. Choose your own copy. Another member’s folder choice never sets yours. To work in their copy, [ask for access](workspace-access.md).
- **No changes.** Verify the chosen folder is inside the intended working tree. Check whether the changes were already committed.
- **Wrong project.** Use **Change folder…** and request a fresh review. Old reviews are tied to their original folder.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Change reviews and sharing](reviews.md)
