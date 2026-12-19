# Using a teammate’s workspace

In a shared channel you can ask to use another member’s copy of a project. Its owner decides what you may do and can change or end it at any time.

## How to use it

1. Both join the same [shared channel](members.md). The owner links a folder to the [workspace](workspaces.md).
2. Open **Workspaces**. Teammates’ copies appear under the workspace as `maya/shop`. Click **Ask to use**.
3. The owner sees the request above the message box, clicks **Choose access…** and selects one of these:

| Access | What the teammate can do |
|---|---|
| **Read only** | Look at the files. |
| **Suggest edits** | Send changes. Nothing is written until the owner accepts it. |
| **Edit and review later** | Create and change files straight away. The owner reviews everything at the end. Deleting is off. |
| **Full access** | The same, and files can be deleted too. The owner has to confirm a warning first. |

![The owner chooses what a teammate may do, with a sentence that explains the choice](../images/workspace-access.png)

4. You are told what is allowed. Click **Open files**, pick a file, edit it and send it. **New file…** and **Delete** appear if the owner allows them. Your own agent can do it as well. For example, ask `@codex fix the total in maya/shop and explain the change`.
5. The owner clicks **Look at it** for a suggestion, or **Review changes** for everything written since the last look. Red is the old text and green is the new text. Accept, decline, keep or undo each file separately.

![The owner reviews a teammate’s changes line by line](../images/workspace-review.png)

## Limits and details

**Change…** and **Remove access** stay next to the teammate’s name. Removing access works immediately. Earlier changes stay in the folder and can still be reviewed.

**Customize** has single ticks for reading, creating, changing and deleting. It can also allow a hidden file by its exact name. Files whose name starts with a dot, files that look like keys or passwords (for example `.env` or `token.txt`) and anything Git ignores stay hidden, also with Full access.

The channel’s host passes requests and files on. Open a folder only in a channel whose host you trust. Give editing rights only to people whose code you would run, because a changed script or test runs when you start it.

Access covers this one folder. It never includes the terminal, other folders or the owner’s agents. Only the owner’s own app writes to the folder, so the owner’s WingsDesk has to be running. A file that changed in the meantime is never overwritten. Text files up to 512 KB are supported, with 20 files in one change.

An agent that other members may use cannot open a teammate’s workspace. This prevents one member from reaching files through another member’s agent. Use the Workspaces panel, or an agent that only you use. After you stop sharing an agent, restart it first.

Everyone in the channel sees a short grey line for each request, decision and change. It names the workspace and the number of files, never their names or contents.

## Troubleshooting

- **No teammate’s copy in the list.** The owner has to link a folder and open Workspaces once. Both need this version of WingsDesk.
- **The app of a teammate does not answer.** The teammate’s WingsDesk must be open and connected to read files. A change you send is kept for up to seven days and handled when their app opens. The list shows its state.
- **File unavailable or changed.** Open the file again to get its newest text, then repeat your edit.
- **Windows.** Opening your own folder to teammates currently works on Linux and macOS. On Windows you can still use a teammate’s workspace.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Jobs, rules and pins](jobs.md)
