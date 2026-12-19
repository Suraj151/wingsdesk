# Change reviews and sharing

A change review connects an agent’s explanation to the lines changed in a Git working tree. Use it to check a fix before deciding whether to keep it.

## How to use it

1. Pick a [workspace](workspaces.md) and ask `@codex show the changes in #shop`. For a useful report, add “Explain the original bug, the fix, and which tests you ran.”
2. Click **Open review** above the message box. To reopen it later, choose **Workspaces → Past reviews** in the same channel.
3. Pick an explanation or a file on the left. **Changed**, **New**, **Deleted** and **Conflicting** separate different kinds of edits. The arrows move between changes. Red lines show the previous version and green lines show the current version.
4. Expand **What changed?** at a specific edit. Use **What’s this?** for an unexplained edit. Asking a follow-up sends a message in the channel. Inspect the question and its audience first.
5. Open **Details** to check the problem, proposed fix, tests and remaining questions. An explanation names the reporting agent. The Git diff alone cannot tell you who made an uncommitted edit.

![A change to the calculation of an order total, with its explanation open](../images/review-example.png)

## Limits and details

### Share a snapshot

A review starts on your computer. Choose **Share** and leave every box clear to send the explanation, file names, change counts and reported tests without a diff. Check specific files to include their full text, including unchanged lines and removed content.

![Share dialog with one file selected for inclusion](../images/share-files.png)

Choose **Preview**. Check names, notes and code for private information. Confirm only after checking the destination channel. The host stores a `.wdreview.json` attachment. Members see the version you sent even after you edit the files again. A selected channel agent can use `chat_read_review` with the message ID and channel for a summary, then specify a shared relative path for its diff. The attachment grants no folder access.

### Reading large changes

Reviews inspect up to 40 files within a time budget. A large file can fall back to a shorter diff. Supported local image previews include PNG, JPEG, GIF and WebP up to 2 MiB per side. Binary files have no text diff to share. A snapshot can contain up to 5 MB of JSON.

## Troubleshooting

- **Out of date.** Ask for a new review against the current files. If the folder was unlinked, restore the original link first.
- **A file has no explanation.** Check the lines directly. A note for a different revision may no longer match them.
- **Share fails.** For a size error, select fewer files. For an incomplete review, narrow the workspace to a relevant project folder and request a fresh review.
- **Tests are listed.** These are agent reports. Check the result and the command, or [run the tests locally](../GUIDE.md#working-with-project-files-and-tests).

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Shared channels and members](members.md)
