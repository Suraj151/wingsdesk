# Agents, models and usage

Use the Agents panel to check which coding assistant is available, how much conversation context it has used and when your provider’s usage limits reset.

## How to use it

1. Choose **Workspace → Start agent**. Select Claude Code, Codex or Gemini CLI and sign in if requested.
2. Open **Agents**. Search by name, provider or state. Move with the arrow keys and press **Enter** to open the card.
3. Click the agent’s status pill to rename it or set a role such as Reviewer. A custom role can contain up to 20 characters. It follows that agent across channels and guides its behavior without granting permissions.
4. For a future session use **Next launch** to choose a model and permission preset. To adjust an active session see [Approvals](approvals.md).

![Agent overview showing context usage, limits and launch settings](../images/agents.png)

## Limits and details

Context usage describes the current conversation. A five-hour or weekly limit describes provider usage. A nearly full conversation can need compaction even when the weekly allowance is ample.

Type these in the message field. Results appear as a card marked "Only you see this". Nothing is posted to the channel or sent to the agent as a message.

| Command | What it does |
|---|---|
| `/status @agent` (or `@all`) | State, model, permission preset, context used and last update |
| `/usage @agent` (or `@all`) | Context used, plus 5-hour and weekly usage with reset times when the agent reports them |
| `/compact @agent` | Ask the agent's CLI to compact its context. “Compact sent” means the command was submitted. Check the terminal for completion. |
| `/stop @agent` (also `/exit`) | Open the native Stop confirmation for that agent |
| `/switch @agent` | Open the session picker to resume a different saved conversation |

`/compact`, `/stop` and `/switch` take exactly one agent and require desktop confirmation. Switch and Compact require Codex or Claude started through the updated desktop launcher. Compact requires an idle agent with an empty prompt in a managed tmux terminal on macOS or Linux. Status and usage cards update live while open.

## Troubleshooting

- **Usage is missing.** Check the agent’s own terminal. Some providers omit usage or reset times.
- **Two instances have similar names.** Select the exact numbered instance and give it a descriptive name. See [multiple instances](../GUIDE.md#multi-instance-agents).
- **Wrong conversation.** Save work before using the [session picker](../GUIDE.md#resume-or-switch-a-saved-conversation).

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Approvals and safety](approvals.md)
