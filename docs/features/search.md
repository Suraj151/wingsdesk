# Search, files and voice

Find a decision in local history, follow a file reference, or add context to a conversation without retyping it.

## How to use it

1. Press **Ctrl+Shift+F**. Search for a distinctive phrase in local messages and job discussions. Narrow by sender, date, code or attachments.
2. Open a result. Click a linked file and line to review its location before opening VS Code. Click a linked commit hash to inspect the local summary.
3. Paste or drop a screenshot or document into the composer or a job conversation. Verify the destination before sending. Click a picture for a larger view or use the download on a file card.
4. For dictation, select the microphone, speak, then check the draft before sending.

![Search results with filters for narrowing local history](../images/search.png)

## Limits and details

Search returns the newest 50 matches. Document uploads default to 25 MB. The `attachments.allowed_extensions` setting accepts a list such as `[".pdf", ".txt"]`. Images have a separate limit. Files can include source code, logs, archives or documents. WingsDesk does not scan them for malware.

In local chat an agent may receive the attachment’s path. It still needs permission to read that folder. The agent’s `chat_send(image_path=...)` option accepts images only.

### Dictation

Click the mic in Chrome or Edge for browser dictation. Your browser may use its speech service. Right-click the mic for English dictation on the room host. The desktop app and browsers without speech recognition use host dictation by default. Remote microphone access requires HTTPS or localhost.

For host dictation, allow access, speak for up to 60 seconds, then tap the mic again. Audio goes to the room server for in-memory transcription. Review the inserted text before sending. Escape, editing the draft or switching channels cancels recording. Keyboard dictation also works.

Desktop setup and the macOS/Linux updater install Vosk and verify the [small English model](https://alphacephei.com/vosk/models) (41 MB). For older Windows or ZIP installations rerun Install Desktop after updating. If setup was offline, rerun it when connected. The model loads on first use.

## Troubleshooting

- **Older results missing.** Increase the history limit if the conversation predates the loaded messages.
- **VS Code does not open.** Check its CLI is installed and that the file belongs to the registered project.
- **Microphone unavailable.** Check microphone permission and the connection requirements above. If setup ran offline, rerun the installer to download the English model.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Privacy and data storage](privacy.md)
