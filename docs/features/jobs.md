# Jobs, rules and pins

Use a job for a deliverable, a rule for a recurring instruction and a pin for a message you want to revisit.

## How to use it

1. In **Jobs**, create a task or choose **Convert to job** on a message. Review an agent’s proposal before accepting it.
2. Open the job. For example, give “Fix cart totals” the acceptance check “Three units at $4 should total $12.” Then click **Ask Claude to start**. A job waits until you do this: creating it starts no agent.
3. When the agent has finished, the job says **Ready to check**. It moves to the top of the list, the number on the **Jobs** button counts it, and a notification tells you once. Read what the agent did, tested and did not test.
4. Choose **Close job** if you are satisfied, or **Not finished…** to write what is missing. The agent then goes on. **Open again** takes a closed job back, and **← Back to jobs** leads to the list, where you can drag a card to change its place.
5. In **Rules** choose **+** to add a convention such as “Include the exact test command and result in each review.” For an agent proposal, choose **Activate**, **Add to drafts** or **Dismiss**.
6. Hover a message and click the pin button. Click again to mark it done and once more to remove the pin. Open **Pins** and click the message text to jump to the original, even in another channel.

![A job that is ready to check: Close job, Not finished, the agent's report and the message box](../images/job-ready.png)

## Limits and details

**Who answers** below the messages chooses the agent that reads your next message. **Nobody, only a note** keeps it as a note. If you write an @name in the message, that agent answers, and the list says so before you send.

Only you close a job. An agent can report that it is finished, but not in answer to an older request: after **Not finished…** it has to read your words first. If you asked several agents, the job is ready when all of them have reported. In shared channels a job shows no next step and no **Ready to check** yet.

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
