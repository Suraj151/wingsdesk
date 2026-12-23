# Agent terminals and alerts

Find an agent that is waiting for input without searching through separate terminal windows.

## Get started

Claude and Codex work in the background on Linux and macOS. No terminal window opens, unless the agent needs you right after its start, for example to sign in. To look at a terminal, choose the agent at the top right, then **Open terminal**.

1. Look above the message field for activity such as reading, editing or waiting. Expand **+N more** to see additional agents.
2. Click **Needs your answer**, or use **WingsDesk → Terminals** and select the named tab.
3. Read the actual prompt. A choice of model, sign-in request and [approval](approvals.md) call for different responses. Enter your answer in the terminal.
4. Return to chat and check the activity indicator. Use **WingsDesk → Do Not Disturb** when you need quiet.

![Test agent terminal tabs in the desktop window](../images/terminal-example.png)

The **Accounts** window shows the new account by itself once a sign-in finishes, whether you signed in from that window, another terminal or VS Code. If you come back before finishing, it shows the account that is still signed in and keeps watching. On macOS, where Claude keeps its login in the keychain, it reads again each time you return to it, and **Refresh** is always there.

You can review a Claude account change from **Agents** or **Approvals**. Both views share one review in the window. After you send a choice, the button stays disabled for that prompt. If the prompt persists, check Claude’s terminal for confirmation. Cancelling lets you review again.

![Account choice sent with the review button disabled](../images/account-review.png)

After switching Claude accounts, you may see **(Branch)** above an empty terminal input. That label needs no reply. If Claude asks you to sign in or choose an option, open its terminal and read the prompt.

![Chat with Codex after switching accounts](../images/account-ready.png)

## Limits and details

The activity bar displays short labels. It keeps drafts, command contents and file paths out of those labels. Only your local keyboard can type through the desktop terminal window.

Open **Agents** to see why an agent stopped. A Codex model choice also appears under **Approvals**. Answer it in the terminal. The app reads visible menus in managed tmux sessions on Linux and macOS. A context percentage alone never triggers a usage-limit warning. The app shows quota reset times when supplied. Check the terminal for details if a turn fails.

Desktop updates refresh Claude alerts only in an unchanged room already enrolled in desktop approvals. They leave custom settings and global CLI configuration alone. Restart the server and desktop app after updating. Relaunch agents after saving work to pick up new hooks and queued-message handling. Older CLIs or different menu wording may not report every alert.

## Troubleshooting

- **No recent signal.** Open the terminal to check the session. An idle agent can still be connected.
- **No alert for a question.** Inspect the terminal directly. Prompt recognition depends on the CLI and its wording.
- **No terminal tab.** Check that the agent was launched through the desktop on Linux or macOS. Use the original terminal for other launchers.

Before quitting, review the running agents and decide whether to stop them.

[All feature guides](../../README.md#feature-docs) · [Next guide · Workspaces and # tags](workspaces.md)
