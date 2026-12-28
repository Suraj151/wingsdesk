# Jobs, rules and pins

Use a job for a deliverable, a rule for a recurring instruction and a pin for a message you want to revisit.

**All jobs** opens cards from your private and team channels. Each card shows its channel next to the title. Opening a job from another channel switches to that channel first. Use **All jobs** to return to the cards. Clear **All channels** to see only the current channel. The list on the left always belongs to the open channel.

Large lists show up to 100 jobs per group at a time. Use **Next** and **Previous** to move between pages within a group. The range above the cards shows your position.

![Browsing a large group of jobs](../images/jobs-pages.png)

## Get started

1. In the left panel click **+** beside **Jobs**, or choose **Convert to job** on a message. Review an agent’s proposal before accepting it. A job keeps the whole text of a message, up to 65,536 characters. A longer text is never cut in silence: a note says how long it is, and the job is not made until you shorten it. The same goes for an agent’s proposal.
2. Talk about the job in the channel. Click the **#** beside its name and the job stands in your message, for example `@claude what is left on #Fix-cart-totals`. The tag shows the job’s state. A question starts no work.
3. To start it, click the job’s name and then **Ask Claude to start**, or **Ask to start** in **All jobs**. A job waits until you do this: creating it starts no agent.
4. When the agent has finished, its report comes into the channel as a card that says **Ready to check**. The left panel says **1 to check** beside **Jobs**. Read what the agent did, tested and did not test.
5. Choose **Close job** if you are satisfied, or **Not finished…** to write what is missing. The agent then goes on. **All jobs** also has the closed ones; **Open again** takes one back.
6. Click a name to read the details in the middle. **← Back to chat** brings you back to where you were. The icons in the top right corner show it beside the chat or at full width, and **×** closes it.
7. Open **Rules** above **Approvals** and select **+ New rule** to add a convention such as “Include the exact test command and result in each review.” For an agent proposal, choose **Activate**, **Add to drafts** or **Dismiss**.
8. Hover a message and click the pin button. Click again to mark it done and once more to remove the pin. Open **Pins** at the top right and click the message text to jump to the original, even in another channel.

![A job that is ready to check: Close job, Not finished, the agent's report and the message box](../images/job-ready.png)

**All jobs** shows cards in their saved order, from left to right and then down. A narrow pane shows one column. Click a title to open its job. Use **Move to To do**, **Make active** or **Close job** to change its status.

To delete several closed jobs, hold Shift and click their titles. Click the delete button showing the selected count and review the confirmation.

![All jobs as cards in a grid, a long title wrapping](../images/jobs-grid.png)

Click a job in the left panel or press Enter on its name to open the conversation immediately. The title appears while messages load. Chat links, job tags, search results, cards and **Accept** on a proposal open the same view. Use **Back to chat** to return or **All jobs** to browse the other cards. If the messages can’t be loaded, the job says so: click **Try again**. If an answer takes longer than 10 seconds, a notice offers **Retry** and **Cancel**.

![A job opened directly from the left panel with its title and reply box](../images/job-direct.png)

## Rename, close and delete

- **A job.** Open it and click **Rename…**, or click its title. **Close job** keeps it under **Closed**. A closed job also has **Delete…**, which asks once and then deletes the job with its messages.
- **A rule.** **Edit** changes its words. **Archive** takes it out of use, and **Reactivate** brings it back. **Delete…** in **Edit**, or beside a rule in the archive, asks once. A deleted rule can’t be brought back.
- **The channel.** When you delete a channel, its jobs move to #general as they are and rules that applied only there go to the archive. Rules used elsewhere keep their other tags.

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
- Projects with submodules, and team channels, have no separate copies yet.
- Some agents ask for permission before they work outside their usual folder.

## Limits and details

**Who answers** below the messages chooses the agent that reads your next message. **Nobody, only a note** keeps it as a note. If you write an @name in the message, that agent answers, and the list says so before you send.

A person closes a job. You can also tell an agent to do it: write “@codex close #Fix-cart-totals” in the channel, or “@codex close this job” in the job. The channel then says who closed it and shows your words, and **Open again** takes it back. Without such a message from the last day, the app refuses. An agent can report that it is finished, but not in answer to an older request: after **Not finished…** it has to read your words first. If you asked several agents, the job is ready when all of them have reported. In team channels a job shows no next step and no **Ready to check** yet.

An agent working inside a job receives its title, status and discussion. Its proposal through `chat_propose_job` needs a human decision. The [local test runner](../REFERENCE.md#working-with-project-files-and-tests) is separate.

The left panel shows jobs for the open channel. A dot on another channel means a job or session there needs you.

### Apply a rule in more than one channel

Open **Rules** above **Approvals** to see your rules together. Search by text or filter by channel. To filter, type a channel name and pick it. Click **×** beside it to see all rules again. The current channel is highlighted on each rule that uses it.

1. Select **+ New rule** and write the instruction. The open channel already appears as a tag. Type part of a name in **Find a channel…** and select a match. Use the arrow keys and Enter to select, Esc to close the list, or Backspace in an empty field to remove the last tag.
2. **All my channels** applies the rule to your own agents everywhere. Select a team explicitly to suggest the rule to everyone in that team.
3. **Save draft** keeps a private rule for review. **Activate** puts it into use. Each selected team gets its own suggestion. Its members approve it independently.
4. To change the channels later, click **Edit channels** under the rule, type a channel name and pick a match. Each selection saves immediately. Click **Done** when you are finished. Turn off **All my channels** to search. Existing team tags stay when you turn it back on. Click **×** on a tag to remove that channel. Removing the last tag leaves the rule unassigned. While a change is being saved, the tag shows a small spinning ring and the line under the field says, for example, **Adding #study…**; a second click sends nothing. If it can't be saved, the tags go back to what was saved, a message says why, and the field says **Not saved. Try again.**

   ![A rule's channel field saving: Adding #study… with a spinning ring](../images/rule-channels-saving.png)

5. When you edit an approved rule, each team keeps its previous wording until it approves the change. Archiving the rule also removes its linked copies from team channels. Reactivating asks those teams again.

Rules for fewer channels come first. A rule just for #design takes priority over a rule for #design and #shop, and both take priority over one for all channels.

A rule can have up to 1,000 characters. A longer one is not saved or cut: WingsDesk says how long it is, and you shorten it. The same applies when an agent proposes a rule. Active rules reach agents on their next trigger and refresh when changed or according to **Settings → Rules → Remind agents of the rules** (default: every 5 messages). In between, an agent gets a short "Rules vN unchanged" line instead of the full text. It always gets the full rules the first time in a channel, after a change and after a failed delivery. Use the buttons on each rule to activate it, return it to drafts or archive it. Rules guide work without changing system permissions.

The Rules page shows rules as cards side by side, in the same order as before (left to right, then the next row). Each card shows the whole rule text; in a narrow pane the cards stand in one column.

![Rules as cards in a grid, a long rule shown in full](../images/rules-grid.png)

![The Rules tab in Settings](../images/settings-rules.png)

### In a team channel

Every member can add, edit and remove jobs and rules. A removed item moves to the archive, and **Undo** brings it back. You can also ask an agent to do it. Job changes apply at once. A rule change by an agent waits until a member approves it, because a rule guides everyone’s agents.

A short grey line in the chat shows who added, edited, removed or restored something.

## Troubleshooting

- **A rule seems ignored.** Check it is active, then choose **Remind agents**. Remove conflicting instructions and keep the active set short.
- **A pin changed status instead of jumping.** Click the message text. The check button changes the status.
- **The work needs several reviewers in sequence.** See [Sessions](sessions.md) for structured turns.

[Three active jobs in All jobs](../images/jobs.png)

[All feature guides](../../README.md#feature-docs) · [Next guide · Search, files and voice](search.md)

## Texts you have not sent yet

A new job behind **+** and an answer in a job wait for you when you open another job, another channel or load the page again. Files you added to an answer are not kept over a reload.

## When two teammates edit at once

Update both the host and the member app to get conflict warnings. If someone saves a different title while you rename a job, copy your selected title before clicking elsewhere. Reopen the job to compare the saved title and apply your changes.

![A member can copy the unsaved job title after a conflict](../images/member-conflict-title.png)

For a shared rule, copy your draft, cancel the edit and reopen the rule to review the latest text.

![A shared rule draft stays available after a conflict](../images/member-conflict-rule.png)

If someone removes the rule while you edit, look in **Archive**. Copy the draft before closing it. Saving is unavailable while the rule is archived.

![Archived rule with the member’s draft](../images/member-rule-gone.png)
