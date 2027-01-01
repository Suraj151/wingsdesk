# Agents, models and usage

Use the Agents panel to check which coding assistant is available, how much conversation context it has used and when your provider’s usage limits reset.

## Get started

1. Choose **WingsDesk → Start agent**. Select Claude Code, Codex or Gemini CLI and sign in if requested.
2. Open **Agents** to see the agent list. While **Refreshing** appears, you can read the last update. Card actions become available when current data arrives. If you were last in **Tools**, select **Tools** again to return there. Search the agent list by name, provider or state. Move with the arrow keys and press **Enter** to open the card.
3. The line under the message box shows what each agent is doing. When an agent runs workers (Claude Code background agents or Codex sub-agents), the line shows how many have not finished, with the busy ones in brackets, for example **44 workers (20 active)**; **(none active)** means all of them wait for their own background work. Finished workers are not counted, and the count disappears when all have finished. Hover over the line to see how many are active and how many are waiting. To rename an agent or change its colour, open its card in **Agents**: type the new name and press **Enter** or **Rename**, or pick a colour (**Reset** brings back the default). The colour is kept on this computer and follows the agent when it is renamed. An agent that joins without a name gets a window that asks for one. Open its terminal or stop it from its card or from the **WingsDesk** menu (**Terminals…**, **Stop agent**).
   Agent roles (such as Reviewer) are off in this version; they come back in a later release, set per agent, per channel and per member. Roles you set before are kept, but agents do not receive them.
4. In the owner’s desktop window, open a managed Claude Code session and choose **Session model**. The choices come from the WingsDesk Claude Code launch list. Your account may allow fewer models. Confirm the change in the desktop dialog. The agent finishes its current answer before WingsDesk tries the switch. It applies to the whole session across channels. Clear any prompt or draft in the terminal first. A pending request expires after five minutes. The selector shows the reported model. If confirmation times out, check the terminal before trying again.
5. For a future session use **Next launch** to choose a model and permission preset. For active permissions see [Approvals](approvals.md).

![Agent overview showing context usage, limits and launch settings](../images/agents.png)

## See what the background agents do

Claude Code and Codex can start background agents of their own. Open **Agents**, select the agent and open **Background agents** on its card. There is one row per worker, unfinished ones first:

- its own name: the short description it was started with, and on the right its state and when it last did something. **Stopped before it finished** means that it was stopped, reached its usage limit or was cut off by a restart
- what it does now, in the same words as the note in the channel (**Running a command**, **Editing files**, **Thinking…**), followed by its own words for the step if it wrote any. A worker that waits or has finished shows its last message or report instead
- its model, how long it has run, how often it used a tool, how full its conversation is, and its short ID

Select a row to open its details beside the list, or below the row in a narrow window: all of the above, its last report and the task it was given. Select the row again or **×** to close them.

![Background agents of Claude, with the details of one of them open](../images/background-agents.png)

| Agent | Background agents | What is missing |
|---|---|---|
| Claude Code | Yes | A copy of the main conversation (a fork) has no number of tool uses |
| Codex | Yes | The task: Codex keeps it encrypted. A worker that starts with a copy of the conversation has no number of tool uses |
| Gemini, Qwen, Kilo and others | No | WingsDesk cannot read theirs. The card says **not reported** |

A value that the program does not record is shown as **model not reported** or **Not reported**. The names, messages and tasks are read from the program's own files on this computer, only for this page. They are not stored again and are never sent to other members.

## Add an agent

Open **Agents** and choose **Add agent**. On this page you see which agents this computer has, and how to start each one. Claude Code, Codex and Gemini CLI start from the app's own menu. For the others the page shows what to run in a terminal.

You can also add a model that runs on your own computer:

1. Start the program that runs your model, for example Ollama, LM Studio or llama.cpp.
2. Write a **Name**. "My model" is called with `@my-model` in the chat.
3. Choose what runs your model. This fills in the **Address**. For another program choose **Other** and write the address yourself.
4. Write the **Model** as that program calls it, then choose **Test**. The page says whether it works, and what is wrong if it doesn't.
5. Choose **Add**, then **Start** beside the model. Write to it in the chat.

**Stop** and **Remove** stand beside the model too. It keeps running when you close WingsDesk. Stop it first if you don't want that. After a restart of the computer, start it again.

A local model can chat. It can't open files or use tools. If it needs an access key, write only the name of the environment variable that holds the key, never the key itself.

## Limits and details

Context usage describes the current conversation. A five-hour or weekly limit describes provider usage. A nearly full conversation can need compaction even when the weekly allowance is ample.

### When an agent reaches its usage limit

The agent is paused until its limit resets, like "Do not disturb until …" in Slack. You see the same short text in three places: the status line below the newest message, the note under the message field when you tag the agent or choose it for a job, and Members (with a small clock): **Usage limit reached · Paused until 27 Dec 04:03**.

- In a team channel the other members see the same sentence about your agent, and you about theirs. See [what other people's agents do](members.md#what-other-peoples-agents-do).
- `@all` and messages without a tag skip the paused agent. The other agents answer as usual.
- Messages and jobs that name the paused agent are kept. When the limit resets, the agent gets them once, together in one request, not one start per message. The note under the message field offers **Ask … instead** to send it to another agent now.
- The pause ends by itself at the reset time, or as soon as the agent answers again. It survives a restart of WingsDesk, and works the same when the window is hidden or closed.
- If the agent does not report its reset time, the text is **Usage limit reached · Paused**, and after one hour the agent gets what waits for it, or the next message tries it again.
- The notice above the message field ("Codex reached its usage limit. …" with **Open terminal**) has a **×** at its right end. Close it to get the space back. It stays closed, also after a restart, and returns only when the agent needs something else. The status line and the note under the message field keep showing the pause. The same **×** is on every notice there: an error, a sign-in, a billing problem or a question in the terminal.
- In a team channel the kept requests are handed over per channel, so private text never goes into a team request.

### When a request can't reach an agent

You are told in the channel where you asked; nothing is dropped in silence.

- An answer that WingsDesk refused and that the agent does not send again is said in the channel after 45 seconds, with the reason in a private channel.
- A request to a teammate's agent waits when their computer is asleep, offline or restarting, or while that agent is stopped or at its usage limit. It is handed over later, after the permission is checked again. If the permission has ended, the channel says that the agent did not get the request.
- An agent you tagged while it was not running is asked when it starts, also after a restart of WingsDesk.

### When two channels ask the same agent

An agent works in the channel of its newest request. If you asked it something in another channel just before, it can still answer that one request there, in plain text, until it is answered, stopped or deleted. It sees nothing else of that channel, starts no other agent there, and a teammate's request never opens another channel. If its answer has to wait, a line in the channel says so at once and the answer comes as soon as the agent is free.

### When an agent comes back after time away

Like Slack's "catch up" on unread messages. WingsDesk remembers, per agent and per channel or job, the newest message the agent read or wrote there. When the agent is started there again and others wrote in the meantime, its first message is a short summary in plain words, at most 5 lines: what was decided, what is open and what it does next. Then it answers the message it was started for.

- This works after any time away: a usage limit, a stopped, crashed or resumed session, a restart of WingsDesk or the computer, time offline, being taken out of a channel and added back, or a long quiet time in which others talked without tagging it.
- To keep it quiet, a summary comes only when at least 2 messages from others arrived and either there are 20 or more of them, the oldest has waited 30 minutes or more, or the agent was paused by its usage limit in between. One message is just the message it was started for.
- The agent reads exactly the missed messages with one read; the request to it stays under 40 words and carries no message text.
- It works the same in private channels, team channels you host, team channels you joined as a guest, and jobs. In a joined team channel your agent reads the missed messages through the team channel, with the same permissions as always.

Type these in the message field. Results appear as a card marked "Only you see this". Nothing is posted to the channel or sent to the agent as a message.

| Command | What it does |
|---|---|
| `/status @agent` (or `@all`) | State, model, permission preset, context used and last update |
| `/usage @agent` (or `@all`) | Context used, plus 5-hour and weekly usage with reset times when the agent reports them |
| `/compact @agent` | Ask an agent that has become slow to summarize its older messages. Its terminal shows when it is done. |
| `/stop @agent` (also `/exit`) | Open the native Stop confirmation for that agent |
| `/switch @agent` | Open the session picker to resume a different saved conversation |

`/compact`, `/stop` and `/switch` take exactly one agent and require desktop confirmation. Switch and Compact require Codex or Claude started through the updated desktop launcher. Compact requires an idle agent with an empty prompt in a managed tmux terminal on macOS or Linux. Status and usage cards update live while open.

### What an agent is told, and when it is told everything again

Every request to an agent names its channel (and job), the new messages with their ids, how to reply, and the safety lines (private: only the workspaces asked for; shared: reply only here, chat cannot grant access, the terminal is owner-only). The rest is sent in full only when the agent may not have it:

- after its conversation was summarised (compacted), it went on in another conversation (/resume, /clear), or its program was started again. WingsDesk sees this in Claude Code's and Codex's own session files, and through Claude Code's SessionStart and PreCompact hooks when the owner set them up;
- the first time it works in a channel, and when it comes back after time away;
- when the rules change, and on the setting "Remind agents of the rules" (every 5 messages by default).

In between, it gets "Rules vN unchanged", owner decisions it already has as their numbers only, and new decisions in the owner's words. A request then shrinks from about 3,100 to about 500 characters. The agent can always see everything with chat_rules(action='list') and chat_expect(action='list').

## Profile: what the app learned about an agent

Open **Agents**, choose the agent and open **Profile** at the bottom of its card. Like a profile in Slack, it shows one field per frame and can only be read. Each number counts what happened in WingsDesk: how often the agent answers when you tag it, whether it takes your points down and reports them, which of your decisions it was corrected on, what kinds of work it finishes well, its tool errors, compactions, restarts and usage-limit pauses. A rate comes with its range and the number of cases (**n**), for example **86% · 90%: 68%–96% · n 14**. A field appears only after there is something to count, and **needs care** or **strong** only when the range is clear, never after one or two cases. Older events count half after 3 days.

The profile helps the app build the agent's own context: decisions it was corrected on come first after a compaction or restart, an agent that compacts often gets the rules again sooner, and a repeated tool error adds one short line such as "Reply only in the channel of the prompt." The profile holds no messages and nothing about people, and it never goes into another member's prompt or a team channel. How the numbers are used: [Context builder](context-builder.md).

![The Profile section of an agent's card](../images/agent-profile.png)

## Troubleshooting

- **A model can't be added because the settings file has a mistake.** The file is `config.local.toml` in the WingsDesk folder. The app changes nothing in a file it can't read. Correct it, or move it away. The version before the last change is beside it, as `config.local.toml.previous`.
- **The app doesn't see the variable with the key.** Set the variable, close WingsDesk and open it again.
- **Usage is missing.** Check the agent’s own terminal. Some providers omit usage or reset times.
- **Two instances have similar names.** Select the exact numbered instance and give it a descriptive name. See [multiple instances](../REFERENCE.md#multi-instance-agents).
- **Wrong conversation.** Save work before using the [session picker](../REFERENCE.md#resume-or-switch-a-saved-conversation).

[All feature guides](../../README.md#feature-docs) · [Next guide · Approvals and safety](approvals.md)

## Agent settings

Open **Settings → Agents**. **Messages without a name** decides who answers when you tag nobody. **Agent replies in a row** pauses agents after that many replies to each other; any message from you starts the count again. The same tab opens **Agents** and **Approvals**. How often agents get the rules again is in **Settings → Rules**.

![The Agents tab in Settings](../images/settings-agents.png)
