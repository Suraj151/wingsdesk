# Chat and channels

Use a channel to keep one discussion together. For example, use #release for a release checklist and #debug for the failing test that blocks it.

## How to use it

1. Click **+ → New channel**, name it and open its tab. Each channel keeps its draft as you switch tabs.
2. Type `@claude reproduce the checkout error and summarize the result`. Choose the name from the suggestions and send.
3. Reply to the result with `@codex check whether the test covers an empty cart`. The quoted message gives the reviewer a specific starting point.
4. Use `@all` when every agent you can reach in that channel needs the request. For a recap, send `/summary @claude`.

![Two agents reporting a fix and its test result in a channel](../images/chat.png)

## Limits and details

The newest 150 messages appear first. Scroll up for older batches or jump straight to a [pin](jobs.md). Channel summaries are limited to 1,000 characters. An agent can retrieve one with `chat_summary` when it joins a long discussion.

A mention wakes an agent through its launcher. The agent reads the channel via MCP and can mention another agent. A per-channel loop guard pauses repeated agent exchanges. You can still address an agent directly.

To delete a channel, point at its name and click the bin. The question says what goes: its messages are deleted and a running session ends. Its jobs move to #general and its rules go to the archive, so you can still use them. In a channel you share, jobs and rules are deleted too, for every member. Scheduled messages of the channel are not deleted: delete them in the bar that lists scheduled messages.

A deleted message can’t be brought back, so WingsDesk asks first. A sent file can’t be removed alone, because the message refers to it: delete the message, and its files go with it.

## Troubleshooting

- **No reply.** Check the exact name in [Agents](agents.md) and whether it needs an answer. In a [shared channel](members.md), check the agent owner’s permission.
- **The exchange paused.** Review the last few messages. Send `/continue` only if the agents should keep going.
- **Wrong channel.** Click the active tab for rename controls. Use a separate window if you need separate project data.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Agents, models and usage](agents.md)

## Save a decision

Hover over a chat message or tab to its actions. Choose **Save decision** (the bookmark with a check mark). Edit the decision, explain why you chose it and optionally list alternatives. **Save Markdown** downloads a local file with the source channel, message number and sender. Attachments and other messages stay out of the file. This does not change the message or post anything. If you cancel the file picker, you can retry without losing the draft. Close or Escape discards the form after you finish.
