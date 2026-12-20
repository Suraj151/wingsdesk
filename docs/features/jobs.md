# Jobs, rules and pins

Use a job for a deliverable, a rule for a recurring instruction and a pin for a message you want to revisit.

## How to use it

1. In the left panel click **+** beside **Jobs**, or choose **Convert to job** on a message. Review an agent’s proposal before accepting it.
2. Talk about the job in the channel. Click the **#** beside its name and the job stands in your message, for example `@claude what is left on #Fix-cart-totals`. The tag shows the job’s state. A question starts no work.
3. To start it, click the job’s name and then **Ask Claude to start**, or **Ask to start** in **All jobs**. A job waits until you do this: creating it starts no agent.
4. When the agent has finished, its report comes into the channel as a card that says **Ready to check**. The left panel says **1 to check** beside **Jobs**. Read what the agent did, tested and did not test.
5. Choose **Close job** if you are satisfied, or **Not finished…** to write what is missing. The agent then goes on. **All jobs** also has the closed ones; **Open again** takes one back.
6. Click a name to read the details in the middle. **← Back to chat** brings you back to where you were. The icons in the top right corner show it beside the chat or at full width, and **×** closes it.
7. Click **+** beside **Rules** to add a convention such as “Include the exact test command and result in each review.” For an agent proposal, choose **Activate**, **Add to drafts** or **Dismiss**.
8. Hover a message and click the pin button. Click again to mark it done and once more to remove the pin. Open **Pins** at the top right and click the message text to jump to the original, even in another channel.

![A job that is ready to check: Close job, Not finished, the agent's report and the message box](../images/job-ready.png)

## Rename, close and delete

- **A job.** Open it and click **Rename…**, or click its title. **Close job** keeps it under **Closed**. A closed job also has **Delete…**, which asks once and then deletes the job with its messages.
- **A rule.** **Edit** changes its words. **Archive** takes it out of use, and **Reactivate** brings it back. **Delete…** in **Edit**, or beside a rule in the archive, asks once. A deleted rule can’t be brought back.
- **The channel.** When you delete a channel, its jobs move to #general as they are and its rules go to the archive.

## Work in a separate copy

Two agents that change the same folder can overwrite each other. Give a job its own copy of the project:

1. Open the job and click **Work in a separate copy…**. Choose one of the channel’s workspaces. It needs change tracking and at least one commit. The page says how much disk space the copy needs. **Changes you have not committed yet are not in the copy**: it starts from your last commit.
2. Click **Make the copy**. The job shows the project, the branch, the folder and the disk space. When an agent reads the job, it is told to work in that folder only. Your own folder and your branch stay as they are.
3. **Review changes** shows everything that changed since the copy was made. **Back to the job** takes you back.
4. **Bring into the project…** first lists the files. **Bring over** then writes them into your project as ordinary changes. Nothing is committed or pushed. You can do this again after more work; only what is new comes over.
5. **Remove copy…** says how many changed files are not in the project yet, and asks. If the copy has commits that are nowhere else, its branch is kept and the page names it.

If you and the copy changed the same file in different places, both changes are put together, and the list says so. If they don’t fit, **nothing at all is written** and the job names the files. Make such a file the same in both folders, or undo one of the two changes, and try again.

- Closing a job keeps its copy. A job whose copy still has work in it can’t be deleted: remove the copy first.
- The copy lies in WingsDesk’s own data folder, never inside your project. The history is not stored twice.
- If somebody deletes the copy’s folder, or the project is moved, the job says so.
- Files that Git ignores, such as build results or a local settings file, are not in the copy and don’t come over.
- The project’s own hooks and filter programs don’t run. With Git LFS the copy has only the small placeholder files.
- Projects with submodules, and shared channels, have no separate copies yet.
- Some agents ask for permission before they work outside their usual folder.

## Limits and details

**Who answers** below the messages chooses the agent that reads your next message. **Nobody, only a note** keeps it as a note. If you write an @name in the message, that agent answers, and the list says so before you send.

A person closes a job. You can also tell an agent to do it: write “@codex close #Fix-cart-totals” in the channel, or “@codex close this job” in the job. The channel then says who closed it and shows your words, and **Open again** takes it back. Without such a message from the last day, the app refuses. An agent can report that it is finished, but not in answer to an older request: after **Not finished…** it has to read your words first. If you asked several agents, the job is ready when all of them have reported. In shared channels a job shows no next step and no **Ready to check** yet.

An agent working inside a job receives its title, status and discussion. Its proposal through `chat_propose_job` needs a human decision. The [local test runner](../GUIDE.md#working-with-project-files-and-tests) is separate.

Jobs and rules belong to the channel they were made in, and the left panel shows only those of the open channel. A new rule applies in this channel; **Applies in** or **Use in all channels** makes it hold everywhere, and **Only in #channel** takes that back. Agents are told only the rules of the channel they are asked in. Rules written before this update hold in all channels. Shared channels have their own jobs and rules. A dot on a channel in the list means a job or session there needs you.

Rules have a 160-character limit. Active rules reach agents on their next trigger and refresh when changed or according to **Remind agents of the rules**. Drag a rule between **Active**, **Drafts** and **Archive**. Rules guide work without changing system permissions.

### In a shared channel

Every member can add, edit and remove jobs and rules. A removed item moves to the archive, and **Undo** brings it back. You can also ask an agent to do it. Job changes apply at once. A rule change by an agent waits until a member approves it, because a rule guides everyone’s agents.

A short grey line in the chat shows who added, edited, removed or restored something.

## Troubleshooting

- **A rule seems ignored.** Check it is active, then choose **Remind agents**. Remove conflicting instructions and keep the active set short.
- **A pin changed status instead of jumping.** Click the message text. The check button changes the status.
- **The work needs several reviewers in sequence.** See [Sessions](../GUIDE.md#sessions) for structured turns.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Search, files and voice](search.md)
