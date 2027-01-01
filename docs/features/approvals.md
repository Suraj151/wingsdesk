# Approvals and safety

Review a specific operation requested by a local agent. A teammate’s chat reply, a role and a shared review are separate from your computer’s permission controls.

## Get started

1. On Ubuntu, open **Approvals** at the bottom left and select **Pair** to review requests in the app. Confirm in the system password window. Pairing lasts up to eight hours and ends when the server restarts. If you prefer to answer requests in a terminal, open **WingsDesk → Terminals** and skip pairing.
2. Click **Approvals** when its counter shows a pending request. If you see **Review privately**, open it to inspect the details.
3. Check the agent, target folder, command and expected effect. Click **Run once** to approve a command or **Deny** to reject it. Other requests may say **Allow once**. If you need clarification, ask the agent before allowing it.

![A test request in the desktop approval workflow](../images/approval-example.png)

## Limits and details

**Chat access.** Setup asks whether agents may read and post in this chat, and
read workspaces they already have access to, without an approval each time.
Changing or copying files in a workspace is not included, and neither is shell access. Installs from
before this question are asked once, the next time you start an agent. Change it
later with `desktop_setup.py --chat-access on` or `off`, then restart the agents. For reading workspaces the
change counts at once.

**Agents → Current permissions → Change permissions…** opens a native chooser for the selected running agent on macOS or Linux. Wait until the agent is idle, leave its terminal input empty and choose a mode. The app targets only that agent and keeps its conversation open. No change is saved to the next-launch preset.

- **Codex** offers Ask for approval, Approve for me, Full Access and Read Only. Full Access allows file changes outside the workspace and network access without approval. Read the warning in the desktop dialog, check the acknowledgement and click **Enable Full Access**. Cancel leaves the session unchanged. If the terminal or warning cannot be verified, check the terminal before retrying. Incoming chat prompts wait while the permission menu is open. You accept it once: WingsDesk then answers the same question in Codex's terminal for this session. If it does not recognise that question word for word, it leaves the choice to you and the chat shows **Open terminal**.
- **Claude Code** offers modes supported by its running terminal. A standard launch cannot enable bypass permissions on demand.
- Check the terminal for the active mode. The dashboard shows the requested mode while it waits for Codex to report effective permissions on the next turn. For agents launched before this feature was installed, use the CLI controls or relaunch once through Workspace after saving your work.

**Agents → Next launch** sets each agent's model and permission preset. The
presets offered never include bypass or skip-permissions modes. Changes take
effect the next time that agent starts.

## Troubleshooting

- **Skipped pairing.** Use **Approvals → Pair** within five minutes of the request. If it has moved to the terminal, answer it there.
- **Approval in terminal.** Open the named [agent terminal](terminals.md). On macOS and Windows use the terminal for approval decisions. Claude Code may ask about room hooks on first launch.
- **Permission change unavailable.** Wait until the agent is idle and its prompt is empty. Check the currently reported mode before proceeding.

[All feature guides](../../README.md#feature-docs) · [Next guide · Agent terminals and alerts](terminals.md)
