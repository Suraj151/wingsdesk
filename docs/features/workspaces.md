# Workspaces and # tags

A channel can discuss several repositories. A workspace gives one project a stable tag while each member chooses a local folder.

## How to use it

1. Open **Workspaces** at the top right. Enter a name such as `shop` and click **Add**. Start with a letter and use up to 40 letters, digits, underscores or hyphens.
2. Click **Choose folder…** and select your local Git project. Click **View changes** to inspect the files immediately.
3. In chat type `@codex show the changes in #sh`. Pick **Workspace · shop** from the filtered list. The label distinguishes a workspace from a job, rule or channel with the same name.
4. Send the request and open the [review](reviews.md). On a teammate’s computer, link their own copy to the same workspace name.

![The picker distinguishes a workspace and channel with the same name](../images/tag-picker.png)

Click a suggestion or move with the arrow keys and press **Enter**. **Tab** accepts a suggestion. **Escape** closes the list. Enter without a highlighted suggestion sends the message. Plain text and pasted names stay plain until you select an entry.

![A linked folder, View changes and the list of past reviews](../images/workspaces.png)

## Limits and details

A selected reference carries an ID. An exact workspace name also works. If several workspaces exist, specify one. A private channel can also suggest jobs, rules and channels. Shared channels offer workspace tags.

**Git status and commit draft** shows counts, locally known tracking status and an editable draft based on staged file names. Copy it into your Git tool if useful. Viewing changes does not fetch, stage or commit. The folder can contain edits by several people and agents.

**Unlink** removes the local association and leaves the files intact. **Workspace → New window…** creates a separate project room with its own history and terminals.

## Troubleshooting

- **No folder on this computer yet.** Link your local copy. Another member’s folder choice never sets yours. To work in their copy, [ask for access](workspace-access.md).
- **No changes.** Verify the chosen folder is inside the intended working tree. Check whether the changes were already committed.
- **Wrong project.** Use **Change folder…** and request a fresh review. Old reviews are tied to their original folder.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Change reviews and sharing](reviews.md)
