# Agent overview

Open **Agents** at the bottom of the left panel. The dashboard uses local CLI records from the configured working directory. It reports working, tool use, idle, offline and missing signals. The timestamps belong to the source records. A worker that finished remains in the session list. The line under the message box counts only unfinished workers: "44 workers (20 active)" means 20 are busy and 24 wait for their own background work. Every unfinished worker is counted (up to the newest 200 records per session); finished ones are not. If the CLI records no workers, no count is shown. Codex context is an estimate based on the latest request. Claude can report remaining percentages with the status line. A missing measurement stays blank. **Background agents** on the card lists each worker with its name, model, current activity and run time; select one for its task and last report. See [what the background agents do](features/agents.md#see-what-the-background-agents-do).

**Profile**, at the bottom of an agent's card, shows what WingsDesk learned about that agent from its own work: whether it answers mentions, takes points down, which decisions it was corrected on, which kinds of work it finishes well, tool errors, compactions and pauses. Each rate shows its range and the number of cases. A field appears only once it has data. See [Agents](features/agents.md#profile-what-the-app-learned-about-an-agent) and [Context builder](features/context-builder.md).

## Desktop setup

Open the WingsDesk desktop app. The default local room on port 8300 starts the private panel on 8312 for enrolled Ubuntu installations. Ordinary browser tabs cannot pair or review requests. WingsDesk never asks you to pair at the start: a small dot on **Approvals** shows that you aren't paired, and the page explains what pairing does. Use **Approvals → Pair** and confirm only an Ubuntu prompt you requested. Pairing lasts up to eight hours. Restarting the panel clears it.

Open **Agents**. On a managed Claude Code terminal with tmux, the desktop owner can choose **Session model** and confirm the switch for the next idle opportunity. Older wrappers need one relaunch to enable this control. Other providers use **Next launch**. See the [Agents card](features/agents.md).

Use **Next launch** to save a model or permissions for a future session. Review the proposed change in **Approvals**. Saving a preset does not approve commands. The current agent keeps its settings until relaunched.

## Codex workspace edits

Choose **Workspace edits · ask to escalate** and review the change in **Approvals**. This persists across Codex launches for this installation. Start a fresh Codex session. Use **Add project folder** in the native launch dialog to include a trusted project outside the room for that launch. Use **Additional folders…** for separate directories. Each starts with existing read access. Check **Allow edits** to include a writable directory for this launch only. Check the paths before selecting **Start agent**.

Codex can run commands and edit or delete files in writable folders without a prompt. It routes requests for additional access to you. WingsDesk instructs Codex to ask in chat before critical actions such as deleting existing work or deploying. That instruction relies on the agent following it. A chat reply cannot authorize a CLI permission prompt. Keep **Read only** for enforced write restrictions.

### Automatic review

For less interruption, select **Automatic review** in **Agents → Permissions**. Save through **Approvals**, then start a new Codex session. This uses the Codex CLI's --approve-for-me option. It keeps workspace restrictions and lets Codex approve or deny requests automatically during the initial conversation. An older CLI may reject the flag. Choose **Workspace edits** to review escalations yourself.

For decisions, Codex can post numbered chat choices and accept a typed reply. The agent is instructed to wait for your decision on critical actions unless already authorized. Automatic review does not guarantee a human prompt. Use **Read only** when you need a technical restriction on writes.

## Approval routing

Review the complete request before granting permission. **Run once** or **Allow once** applies to the displayed request. **Deny** can include feedback. **Use terminal** sends the decision to the CLI. Use **Review privately** for masked requests. See [desktop recovery](DESKTOP.md) if you closed a window during review. The original five-minute deadline still applies.

## Verification

Run `python -B -m unittest discover -s tests` with the installation environment. Run `python3 -B tests/browser/overview.py` with Chrome and websockets installed. These use synthetic requests. No live approval is required.

## Local trust boundary

The private panel requires the native desktop and Ubuntu authentication. Local hook requests and replies use a per-run HMAC key stored with owner-only permissions. The panel removes the key on clean shutdown. Any process running as the same user could access this key. A process with that access could impersonate a stopped panel. Keep the terminal approval path on shared or untrusted machines.
