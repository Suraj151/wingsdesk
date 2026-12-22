# Agents, models and usage

Use the Agents panel to check which coding assistant is available, how much conversation context it has used and when your provider’s usage limits reset.

## How to use it

1. Choose **WingsDesk → Start agent**. Select Claude Code, Codex or Gemini CLI and sign in if requested.
2. Open **Agents** to see the agent list. If you were last in **Tools**, select **Tools** again to return there. Search the agent list by name, provider or state. Move with the arrow keys and press **Enter** to open the card.
3. The line under the message box shows what each agent is doing. To rename an agent or change its colour, open its card in **Agents**: type the new name and press **Enter** or **Rename**, or pick a colour (**Reset** brings back the default). The colour is kept on this computer and follows the agent when it is renamed. An agent that joins without a name gets a window that asks for one. Open its terminal or stop it from its card or from the **WingsDesk** menu (**Terminals…**, **Stop agent**).
   Agent roles (such as Reviewer) are off in this version; they come back in a later release, set per agent, per channel and per member. Roles you set before are kept, but agents do not receive them.
4. For a future session use **Next launch** to choose a model and permission preset. To adjust an active session see [Approvals](approvals.md).

![Agent overview showing context usage, limits and launch settings](../images/agents.png)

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

Type these in the message field. Results appear as a card marked "Only you see this". Nothing is posted to the channel or sent to the agent as a message.

| Command | What it does |
|---|---|
| `/status @agent` (or `@all`) | State, model, permission preset, context used and last update |
| `/usage @agent` (or `@all`) | Context used, plus 5-hour and weekly usage with reset times when the agent reports them |
| `/compact @agent` | Ask an agent that has become slow to summarize its older messages. Its terminal shows when it is done. |
| `/stop @agent` (also `/exit`) | Open the native Stop confirmation for that agent |
| `/switch @agent` | Open the session picker to resume a different saved conversation |

`/compact`, `/stop` and `/switch` take exactly one agent and require desktop confirmation. Switch and Compact require Codex or Claude started through the updated desktop launcher. Compact requires an idle agent with an empty prompt in a managed tmux terminal on macOS or Linux. Status and usage cards update live while open.

## Troubleshooting

- **A model can't be added because the settings file has a mistake.** The file is `config.local.toml` in the WingsDesk folder. The app changes nothing in a file it can't read. Correct it, or move it away. The version before the last change is beside it, as `config.local.toml.previous`.
- **The app doesn't see the variable with the key.** Set the variable, close WingsDesk and open it again.
- **Usage is missing.** Check the agent’s own terminal. Some providers omit usage or reset times.
- **Two instances have similar names.** Select the exact numbered instance and give it a descriptive name. See [multiple instances](../GUIDE.md#multi-instance-agents).
- **Wrong conversation.** Save work before using the [session picker](../GUIDE.md#resume-or-switch-a-saved-conversation).

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Approvals and safety](approvals.md)

## Agent settings

Open **Settings → Agents**. **Messages without a name** decides who answers when you tag nobody. **Agent replies in a row** pauses agents after that many replies to each other; any message from you starts the count again. The same tab opens **Agents** and **Approvals**. How often agents get the rules again is in **Settings → Rules**.

![The Agents tab in Settings](../images/settings-agents.png)
