# Change reviews and sharing

A change review connects an agent’s explanation to the lines changed in a Git working tree. Use it to check a fix before deciding whether to keep it.

## How to use it

1. Pick a [workspace](workspaces.md) and ask `@codex show the changes in #shop`. For a useful report, add “Explain the original bug, the fix, and which tests you ran.”
2. While an agent makes a review you asked for, the line above the message box says **… is preparing the review…**. It changes when the review is ready, or when the agent stops or goes offline. Click **Open review** above the message box. To reopen it later, choose **Workspaces → Past reviews** in the same channel.
3. Pick an explanation or a file on the left. **Changed**, **New**, **Deleted** and **Conflicting** separate different kinds of edits. The arrows move between changes. Red lines show the previous version and green lines show the current version.
4. Expand **What changed?** at a specific edit. Use **What’s this?** for an unexplained edit. Asking a follow-up sends a message in the channel. Inspect the question and its audience first.
5. Open **Details** to check the problem, proposed fix, tests and remaining questions. An explanation names the reporting agent. The Git diff alone cannot tell you who made an uncommitted edit.
6. For a local text diff, choose **Mark reviewed** and then **Hide reviewed** to focus on remaining files. Choose **Show all files** to see everything again. Click **✓ Reviewed** to undo a mark. Marks stay in this browser profile and apply only to the same channel, folder and file version. Reopening after an edit shows that file as unreviewed. Shared snapshots do not include your progress.

![A change to the calculation of an order total, with its explanation open](../images/review-example.png)

## Understand a file that nobody changed

Ask for the part you want to understand, for example `@claude explain how a payment is tried again in #retry-py`. Type `#` and a few letters to pick the file.

1. Click **Open file** above the message box. The whole file opens, with the agent’s explanations at their lines.
2. Choose **Next** to follow the code in the order in which it runs. The lines being explained stand out.
3. Mark any lines with the mouse and choose **Ask about these lines**. Your question goes to the agent as a message in the channel, with the line numbers.

![A whole file with its explanations, opened at the first step](../images/explain-file.png)

### Make a small edit

Choose **Edit**, change the text and choose **See my change**. You see only what differs. **Save** writes the file. Nothing is committed or pushed, and a grey line in the channel says what was edited. In a team channel there is no such line, because it would show the file’s name to everyone.

![Only the edited lines, before they are saved](../images/explain-edit.png)

- If the file changed in the meantime, nothing is overwritten and your text stays in the window.
- Explanations below your edit move along. The explanation of a line you edited goes away, because it may no longer be true.
- Files over 512 KB, files that are not UTF-8 text, ignored files and names that look like keys can’t be opened here.
- For a teammate’s file, use [their workspace](workspace-access.md). Your edit follows the access they gave you.

Colours follow the file’s ending. Without one, the type is found from the first lines. Only the look changes, never the file.

## Limits and details

### Share a snapshot

A review starts on your computer. Choose **Share** and leave every box clear to send the explanation, file names, change counts and reported tests without a diff. Check specific files to include their full text, including unchanged lines and removed content.

![Share dialog with one file selected for inclusion](../images/share-files.png)

Choose **Preview**. Check names, notes and code for private information. Confirm only after checking the destination channel. The host stores a `.wdreview.json` attachment. Members see the version you sent even after you edit the files again. A selected channel agent can use `chat_read_review` with the message ID and channel for a summary, then specify a shared relative path for its diff. The attachment grants no folder access.

### Reading large changes

Use **Older reviews** and **Newer reviews** under **Past reviews** to browse batches of 50 in this channel. Saving new reports no longer deletes older reports in other channels.

![Browsing earlier reviews in the current channel](../images/review-pages.png)

A review shows every changed file, also thousands of them, page by page, without a time limit. A large file can fall back to a shorter diff. Supported local image previews include PNG, JPEG, GIF and WebP up to 2 MiB per side. Binary files have no text diff to share. A snapshot can contain up to 5 MB of JSON.

## Troubleshooting

- **Out of date.** Ask for a new review against the current files. If the folder was unlinked, restore the original link first.
- **A file has no explanation.** Check the lines directly. A note for a different revision may no longer match them.
- **Share fails.** For a size error, select fewer files. For an incomplete review, narrow the workspace to a relevant project folder and request a fresh review.
- **Tests are listed.** These are agent reports. Check the result and the command, or [run the tests locally](../GUIDE.md#working-with-project-files-and-tests).

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Team channels and members](members.md)
