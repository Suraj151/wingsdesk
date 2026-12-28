# Privacy and data storage

Check who can read a message, which files leave your computer and what to keep when moving a room.

## Get started

1. Check the channel before posting. Keep sensitive discussions in a private room. Only join a host you trust.
2. Inspect an agent’s permissions and provider before asking it to read files. A locally hosted chat can still involve a remote AI service.
3. Before sharing a [review](reviews.md), check the file names, explanations and test output even when you select no code. Read the full preview before confirming.
4. Check **Members** for people who can read the channel and manage access to your agents independently.

![A shared review attachment displayed as a card in the destination conversation](../images/shared-card.png)

## Limits and details

| Information | Where it goes |
|---|---|
| Private history, jobs, rules and [what you expect](expectations.md) | The room’s local data directory. Agents you use can read the context available to them. |
| Workspace links | Each computer stores its own folder mapping. Shared members see the workspace name and who has a copy. |
| Files in a workspace you opened to a member | They travel through the channel’s host to that member. The host keeps them only until that member’s app has fetched them, at most seven days. That member’s agents may pass them to their AI provider. |
| Earlier versions and discussions of a file | The computer of the folder’s owner. Members who may read the file can read them. |
| Shared messages, uploads and review snapshots | The host stores them. Channel members can read them. Removing someone cannot recall a downloaded copy. |
| Names, messages and tasks of [background agents](agents.md#see-what-the-background-agents-do) | Only the Agents page on this computer. They are read from the agent program’s own files and not stored again. |
| AI prompts and code | Your configured agent may pass them to its provider. Check that provider’s settings. |
| Dictation | Host dictation sends audio to the room server for in-memory transcription. Browser dictation may use a speech service. |

### Moving your history

Export your full chat history, jobs, rules, and summaries as a portable zip archive. Import it on another machine to pick up where you left off. Open **Settings → Project History** to find the Export and Import buttons.

- **Export** downloads a zip containing your messages, jobs, rules, and channel summaries
- **Import** merges an archive into your current data — new records are added, duplicates are skipped
- Safe to import the same archive twice — the second import changes nothing
- If the archive contains channels that don't exist locally, they're auto-created
- Rules hold in the same channels as before. Those that applied only in a team channel come into the archive of your rules
- Records that can't be read are left out. If the import stops, for example because the disk is full, import the same file again
- Imported messages don't trigger agent responses — they're treated as history, not new activity

The archive contains attachment references. Back up the upload directory separately and protect both copies. Preserve the original configuration and room data for a [desktop update](../GUIDE.md#update-an-existing-installation).

## Troubleshooting

- **Unexpected readers.** Check open invitations, members and agent permissions. Stop sharing sensitive material until you know who has access.
- **Files missing after import.** Restore the uploads as well as the history archive.
- **Unsure what a request permits.** Review it in [Approvals](approvals.md). A message or attachment cannot grant permission on your computer.

[All feature guides](../../README.md#feature-docs) · [Next guide · Chat and channels](chat.md)
