# Search, files and voice

Find a decision in local history, follow a file reference, or add context to a conversation without retyping it.

## Get started

1. Press **Ctrl+Shift+F**. Search for a distinctive phrase in local messages and job discussions. Narrow by sender, date, code or attachments. While a workspace’s [files window](workspace-access.md#the-files-window) is in use, the same keys search in its files.
2. Open a result. Click a linked file and line to review its location before opening VS Code. Click a linked commit hash to inspect the local summary.
3. Paste or drop a screenshot or document into the composer or a job conversation. Verify the destination before sending. Click a picture for a larger view or use the download on a file card.
4. For dictation, select the microphone, speak, then check the draft before sending.

![The search bar: Aa, ab and .* inside the box, filters with counts, and results with the words marked](../images/search.png)

## The search bar

Choose **Filters** and open **more…** under **Sender** to find a person by name. The highlighted border shows which field has focus as you move with **Tab**.

![Find a sender with one highlighted field border](../images/search-sender.png)

When the room has the search engine, the search window shows one search bar. Every long list will use the same bar: chat, jobs, the Rules page, the Sessions list and All workspaces now, and later channels, members, reviews and files.

- **The box and its three switches.** Type words and the list follows after a short pause. The words are matched as typed. Three small switches sit at the right end of the box, as in VS Code. Each one is highlighted while it is on:
  - **Aa** matches upper and lower case exactly (**Alt+C**).
  - **ab** finds whole words only, so `led` does not find `failed` (**Alt+W**).
  - **.\*** treats the words as a regular expression (**Alt+R**). If the expression is broken, the bar says why in red under the box. If the room cannot use regular expressions, a note says so, the switch stays off, and the words are matched as typed.
- **How many.** The line under the box says how many results there are, for example "1,204 results". If the room did not count them all, it says "At least 10,000 results".
- **Look in, sort and filters.** Choose chat, jobs or both. Sort by date, size or name, and turn the order with the arrow. **Filters** shows chips with counts, such as "#design (312)". Click a chip to add it and click again to take it away. Chips in one group add up, and groups narrow each other. **more…** shows every value and gives a box to find one. Type a value that is not shown and press Enter to filter by it. Dates and sizes have from and to fields. **Clear all** removes every filter.
- **The list.** Scroll down and the next results load by themselves. With the keyboard, press Down to go from the box into the list, then Up, Down, Page Up, Page Down, Home and End, and press Enter to open a result. Up on the first result goes back to the box. Escape closes the window; in a list on a page it empties the box.
- **Kept.** The words, switches, filters and sort stay while the page is open, so closing the window and opening it again shows the same search.

Without the engine, and in a channel someone else hosts, the search below works as before.

**On the Rules page, the Sessions list and All workspaces** the bar is only the box with its three switches. The list stays as it is, with its own channel filter. While you type, the results and their count show under the box. Click a result to open what its row opens: a rule's card, a session's result or channel, a workspace's card in its channel. The Rules page searches in the channel chosen in its filter. The Sessions list searches in the open channel and shows the bar once it has more than four rows. All workspaces shows the bar once there are more than three cards. If the list has rules or workspaces of a channel someone else hosts, or the room has no search engine, the list keeps its own search.

![The search bar on the Rules page: the word test found in one rule, with Aa, ab and .* in the box](../images/rules-search.png)

## Limits and details

Without the search engine, search returns the newest 50 matches. Document uploads default to 25 MB. The `attachments.allowed_extensions` setting accepts a list such as `[".pdf", ".txt"]`. Images have a separate limit. Files can include source code, logs, archives or documents. WingsDesk does not scan them for malware.

In local chat an agent may receive the attachment’s path. It still needs permission to read that folder. The agent’s `chat_send(image_path=...)` option accepts images only.

### Dictation

Click the mic in Chrome or Edge for browser dictation. Your browser may use its speech service. Right-click the mic for English dictation on the room host. The desktop app and browsers without speech recognition use host dictation by default. Remote microphone access requires HTTPS or localhost.

For host dictation, allow access, speak for up to 60 seconds, then tap the mic again. Audio goes to the room server for in-memory transcription. Review the inserted text before sending. Escape, editing the draft or switching channels cancels recording. Keyboard dictation also works.

Desktop setup and the macOS/Linux updater install Vosk and verify the [small English model](https://alphacephei.com/vosk/models) (41 MB). For older Windows or ZIP installations rerun Install Desktop after updating. If setup was offline, rerun it when connected. The model loads on first use.

## Troubleshooting

- **Older results missing.** Increase the history limit if the conversation predates the loaded messages.
- **VS Code does not open.** Check its CLI is installed and that the file belongs to the registered project.
- **Microphone unavailable.** Check microphone permission and the connection requirements above. If setup ran offline, rerun the installer to download the English model.

[Search controls](../images/find-large.png)

[All feature guides](../../README.md#feature-docs) · [Next guide · Privacy and data storage](privacy.md)
