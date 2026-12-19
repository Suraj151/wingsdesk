# Jobs, rules and pins

Use a job for a deliverable, a rule for a recurring instruction and a pin for a message you want to revisit.

## How to use it

1. In **Jobs**, create a task or choose **Convert to job** on a message. Review an agent’s proposal before accepting it.
2. Open the job’s conversation. For example, give “Fix cart totals” the acceptance check “Three units at $4 should total $12.” The line below the title says whether the job is to do, active or closed. **Close job** finishes it and **Open again** takes that back. The arrow leads to the list with all jobs, where you can drag a card to change its place.
3. In **Rules** choose **+** to add a convention such as “Include the exact test command and result in each review.” For an agent proposal, choose **Activate**, **Add to drafts** or **Dismiss**.
4. Hover a message and click the pin button. Click again to mark it done and once more to remove the pin. Open **Pins** and click the message text to jump to the original, even in another channel.

![Jobs panel showing tasks at different stages beside the chat](../images/jobs.png)

## Limits and details

An agent working inside a job receives its title, status and discussion. Its proposal through `chat_propose_job` needs a human decision. The [local test runner](../GUIDE.md#working-with-project-files-and-tests) is separate.

Rules have a 160-character limit. Active rules reach agents on their next trigger and refresh when changed or according to **Remind agents of the rules**. Drag a rule between **Active**, **Drafts** and **Archive**. Archive a rule before deleting it. Rules guide work without changing system permissions.

### In a shared channel

Every member can add, edit and remove jobs and rules. A removed item moves to the archive, and **Undo** brings it back. You can also ask an agent to do it. Job changes apply at once. A rule change by an agent waits until a member approves it, because a rule guides everyone’s agents.

A short grey line in the chat shows who added, edited, removed or restored something.

## Troubleshooting

- **A rule seems ignored.** Check it is active, then choose **Remind agents**. Remove conflicting instructions and keep the active set short.
- **A pin changed status instead of jumping.** Click the message text. The check button changes the status.
- **The work needs several reviewers in sequence.** See [Sessions](../GUIDE.md#sessions) for structured turns.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Search, files and voice](search.md)
