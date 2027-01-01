# Chat and channels

Use a channel to keep one discussion together. For example, use #release for a release checklist and #debug for the failing test that blocks it.

## Get started

With the default **Everyone** setting, a message without a mention tags the other person or agent in a two-member channel. In a larger group it uses `@all` when agents are available. Explicit mentions, replies and session turns keep their own recipients.

1. Click **+ → New channel**, name it and open its tab. Use up to 100 lowercase letters, numbers or hyphens. A space becomes a hyphen, so “Web site” becomes `web-site`. Start with a letter or number. The prefix `shared-` is reserved. Each channel keeps its draft as you switch tabs.
2. Type `@claude reproduce the checkout error and summarize the result`. Choose the name from the suggestions and send.
3. Reply to the result with `@codex check whether the test covers an empty cart`. The quoted message gives the reviewer a specific starting point.
4. Use `@all` when every agent you can reach in that channel needs the request. For a recap, send `/summary @claude`.

![Claude and Codex coordinating an edit and reporting the test result](../images/chat.png)

When you open a channel with an unread count, the first unread message appears at the top when there is enough content below it. New replies leave your place intact while you read further up. Use the down arrow to jump to the latest reply.

![The first unread reply in plans with newer messages below it](../images/unread-start.png)

### Add emoji to a message

Click the smiley beside **Attach** in a channel or job, or beside **Send** in a file discussion. Search by name or browse the categories. Choose an emoji to insert it at the cursor or replace selected text. Your message stays in the draft until you send it.

Use the arrow keys and **Enter** to choose, or **Esc** to close. **Recent** keeps the last eight choices in this browser.

![Searchable emoji picker in a channel draft](../images/emoji-picker.png)

Use reactions in channels, job threads and file discussions. For a discussion reply linked from chat, choose **Show in chat** to react on the original message.

Hover over a message or use Tab to reach the five quick reactions. In chat, the standard actions stay on top. Choose 👍, 🙏, 😂, ❤️ or 😢 in the second row. The counts at the bottom right show how many people chose each emoji. In the hover panel, choose another emoji to switch, or the same one again to remove your reaction. A reaction never answers an approval request.

![Standard chat actions above five reactions and grouped counts](../images/message-reactions.png)

The action panel closes when your reaction is saved. If saving fails, it stays open so you can retry. Move the pointer away and back, or use Tab, to open it again.

![Saved thumbs-up with the message actions closed](../images/reaction-saved.png)

Click a count or press Enter on it to see who reacted. Filter by emoji or choose **All**. This list is read-only, including your own row. Press Escape or click × to close it.

![Four people and their reactions in the read-only list](../images/reaction-list.png)

### Copy a picture

Hover over a picture in a channel or job and click **Copy image** on it. The same button is in the picture viewer, and a right-click on a picture offers **Copy image** too. Paste the picture into any app. A moving picture is copied as its first frame.

**Image copied** confirms it. If the window is not allowed to copy pictures, a notice says so and nothing is copied. Hold Shift while you right-click to get the browser's own menu.

![Copy image buttons on the pictures of a message, with the Image copied notice](../images/copy-image.png)

## Limits and details

If WingsDesk does not confirm a message within 8 seconds, a line above the message box says so. The message is kept, and it comes back into the message box if it was not sent, also when the page was loaded again in between.

The newest 80 messages appear first. Scroll up for older batches or jump straight to a [pin](jobs.md). In a team channel one message can have up to 65,536 characters, for the host and for members. A longer one is not sent: it comes back into the message box with its files, so you can shorten it or send it in parts. Channel summaries are limited to 1,000 characters. An agent can retrieve one with `chat_summary` when it joins a long discussion.

In a shared channel, type `#` to [choose a workspace by owner](workspace-access.md). Use `#Sam/shop` for the workspace and `#Sam/shop/src` for its files.

![Choose between two copies of the same workspace](../images/workspace-mentions.png)

A mention wakes an agent through its launcher. The agent reads the channel via MCP and can mention another agent. A per-channel loop guard pauses repeated agent exchanges. You can still address an agent directly.

**All channels**, under the channel list in the left panel, opens every channel as a card in the middle: its kind (private or team), for a team channel how many people are in it, its unread count and last loaded message, with **Open**, **Rename** and **Delete**. Type in **Find a channel** to filter by name, and sort by name or last message. The list shows 100 cards at a time and adds more as you scroll, so it stays quick with thousands of channels. Rename and Delete work as in the left panel, with the same checks and the same question before deleting. #general can only be opened. A team channel someone else hosts has **Leave** instead, with the same question as in its Members window. One that ended or was deleted says so and has **Remove from my list**. When the channels are in the top bar (always in a window 760 px wide or less), **All** beside **+** opens the same page.

![All channels: one card per channel with Open, Rename and Delete, Find a channel and sorting by name](../images/all-channels.png)

Click **Fold panel** above **Channels** to make more room for the open page. You can also drag the divider left or press `Ctrl+B` outside a text field. Click the same button again to expand the panel. To put it below Settings, choose **Settings → Appearance → Fold panel button → Bottom**. This device remembers both the position and whether the panel is folded.

Each channel, session, skill, job and workspace has a **#** shortcut followed by its first letter. Quiet channels stay available. If two shortcuts look alike, hover to see their full names. Click a shortcut or use `Tab` and `Enter` to open it. Scroll within a long list to reach more items. In a short window, the panel itself also scrolls.

Select a group icon to open its list. The buttons for Rules, Approvals, Agents and Settings stay at the bottom. A yellow dot beside Approvals means this device is unpaired. In a narrow window, channels appear in the top bar.

You can fold or reopen the panel while reading a workspace file. The file stays open and the preview resizes with the window.

![A workspace with the left panel folded and the preview still open](../images/folded-workspace.png)

![Left panel folded to icons with counts](../images/panel-folded.png)

**Colours like VS Code**

Open **Settings → Appearance → Theme** and choose **VS Code dark**. It has the grey and the bright text of VS Code’s Dark Modern theme, and its blue accent. If you already chose another accent, that one stays.

![VS Code dark: grey left panel, bright text and the find bar in a file](../images/theme-vscode.png)

To delete a channel, point at its name and click the bin. The question says what goes: its messages are deleted and a running session ends. Its jobs move to #general. Rules that applied only there go to the archive. Rules shared with other channels keep their remaining tags. In a channel you share, jobs and rules are deleted too, for every member. Its scheduled messages are paused and move to #general: start or delete them in the bar that lists scheduled messages. Deleting a team channel [deletes it for everyone](../TEAM_ROOMS.md#delete-a-team-channel). Its name can be used again as soon as everything of it is removed. If that takes a moment, the form for the new channel waits and says so.

A deleted message can’t be brought back, so WingsDesk asks first. A sent file can’t be removed alone, because the message refers to it: delete the message, and its files go with it. A file that something else still uses stays until the last message with it is gone. That holds for a deleted message, **Clear chat**, a deleted channel and a deleted job.

### Send a message later

Write the message, click the clock beside **Send** and choose when it goes out: on a day and time, **In a while from now** or **Recurring**. The lists offer only real days and times. If a script asks for a time or date that does not exist, such as 25:00 or 30 February, or for a repeat of more than a year, it is refused and nothing is scheduled.

In a channel that somebody else hosts, the clock is there when you have [Full system access](workspace-access.md) to the host’s computer. The message then goes to the host’s agents, and the host sees it in the bar too. It is deleted when your access ends.

### Clear a chat

Use the broom beside the pin, or type `/clear`. Both ask the same question first, for example **Clear all messages in #general?** **Cancel** is chosen, so nothing is deleted until you click **Clear chat**. Only the open channel is cleared, for every open window.

![The question after typing /clear: Cancel or Clear chat](../images/clear-chat-question.png)

`/clear`, `/continue`, `/hatmaking` and `/roastreview` are commands only when they stand alone. With other words after them, as in “/clear the build cache, then run the tests”, the text goes to your agents like any message.

## Troubleshooting

- **No reply.** Check the exact name in [Agents](agents.md) and whether it needs an answer. In a [team channel](members.md), check the agent owner’s permission.
- **The exchange paused.** Review the last few messages. Send `/continue` only if the agents should keep going.
- **Wrong channel.** Click the active tab for rename controls. Use a separate window if you need separate project data.

[Left panel](../images/left-panel.png) · [Resize columns](../images/column-width.png)

[All feature guides](../../README.md#feature-docs) · [Next guide · Agents, models and usage](agents.md)

## Save a decision

Hover over a chat message or tab to its actions. Choose **Save decision** (the bookmark with a check mark). Edit the decision, explain why you chose it and optionally list alternatives. **Save Markdown** downloads a local file with the source channel, message number and sender. Attachments and other messages stay out of the file. This does not change the message or post anything. If you cancel the file picker, you can retry without losing the draft. Close or Escape discards the form after you finish.

The channel's name stands at the top of the chat, one step larger than the text size you chose in **Settings**.

![The channel name at the top of the chat](../images/channel-heading.png)
