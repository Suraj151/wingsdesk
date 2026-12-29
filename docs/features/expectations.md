# What you expect

When you ask for something or decide something, an agent takes down what you expect, in your own words. Later you see what came of it, and other agents get your decisions when they start work. You don't have to set anything up.

## Open requests

If a channel switch blocks an agent’s reply, WingsDesk reminds that agent in the original channel or job. It saves only the request number and time. It never sends the reply automatically.

Select a channel and expand **Open requests** in the left panel. The count includes each request once, even when several agents share it. If only questions marked **No work** remain, the section reads **Request decisions**. When space is tight, scroll within that list to reach the other requests. Select a request to see who has it, which points still need work, and what evidence is waiting for a second agent to check. Press **Esc** or **×** to close the details. **Stop reminders** removes the request from tracking on this computer. It leaves running programs alone.

![A request with one point awaiting review and one open point](../images/open-requests.png)

A mention can appear before an agent has replied. An acknowledgment alone keeps it open. For a question, the agent records why no work is needed. A recorded task stays open after a delivery report until a different agent checks it. If the agent misses an instruction, reply to the original message with the correction.

Choose **No work** to read the reason. **Dismiss** removes that entry. If you intended the agent to act, send a new request with the change you want.

![A question with the reason the agent recorded](../images/request-classification.png)

WingsDesk checks recorded work every 30 seconds. After 10 minutes without a recorded update, an idle agent can receive one private reminder covering the requests due together in that conversation. While work remains unresolved, the reminder can repeat after an hour when the agent is idle. Routine reminders stay out of chat. If the agent is unavailable and work has gone two hours without an update, WingsDesk posts a single notice for the affected requests. Existing chat history stays intact.

### Work with a time

When a request names a time ("in 2 hours", "till morning"), WingsDesk keeps it as the due time. At half time and ten minutes before the due time, it asks the agent once to answer **On time** or **Will slip**. The ten-minute question is asked only when that moment lies after the request itself, and when both moments fall together the agent is asked once. If the agent says nothing for five minutes after it was really asked, you get one notice. A delay with a new time moves the due time and you are told once. At the due time without a delivery you get one **overdue** notice. If the computer slept or WingsDesk was closed over a checkpoint, the agent is asked late, not blamed for silence; if it was closed over the due time, you get the overdue notice only. Delivered, withdrawn and deleted requests are left alone.

![The notice above the message box when reminder files cannot be read](../images/task-records-warning.png)

If reminder files can't be read at start, a notice stays above the message box until you close it: **Some task records could not be read.** It names no channel: the reminders of several channels may be affected. Check the original requests, and use **Help → Repair WingsDesk… → Copy report** to ask for help. [Go back](../DESKTOP.md#repair-wingsdesk) can restore a reminder file from a saved copy.

## The line under an answer

Under the answer to your request stands one line, for example **2 of 3 points delivered · 1 not tested**. Until there is an answer, the line stands under your own message. Questions and small talk have no line.

Click the line to see each point:

- **Your words**, quoted from your message. WingsDesk refuses words you didn't write.
- **The result**: *Delivered*, *Not delivered*, *Not tested* or *Open*. An agent can only say *Delivered* together with what it did to see it.
- **Checked by a second agent**, when another agent compared the result with your words and tried it.

![The line under an answer, opened: your words, the result and the proof](../images/expectations.png)

**Not what I meant** marks a point as not delivered. Add a few words if you like. The next agent reads them.

## When you change your mind

Just say it. When your new words change an earlier decision, the agent that takes them down says so, and the new decision counts. A second tag in the same line tells you, for example **1 earlier decision retired**. Click it to see the old words, their date and what replaced them:

- **Undo**: the old decision counts again, beside the new one. Agents can't retire it for the same words again.
- **Only for this request**: the old decision counts, and the new words hold just for this request.
- **Show in Decisions** opens it in the list of the channel. **Show message** goes to the message it came from.

![The second tag, opened: the old words, what replaced them, and Undo](../images/expectations-retired.png)

Other things the tag can say:

- **1 exception**: you asked for something else in one request only. The earlier decision stays. The exception ends when an agent reports the request as done, or after a day.
- **1 decision to confirm**: the earlier decision must stay, or an agent got it wrong before (you chose **Not what I meant**, or it was reported as not delivered). It still counts until you choose **Replace** or **Keep both**.
- **1 earlier point retired**: a point of an earlier request that you changed or took back.

WingsDesk never retires a decision only because the words are similar. It shows the agent up to five earlier points that share words with the new one, and the agent judges what you meant. If the agent says nothing, both hold.

## Decisions for later work

Some points hold for longer than one request, for example "in every list of changes, put the newest change first". The agent marks them for the channel. When an agent starts work in this channel later, it gets these decisions, also when the new request is about another page. Up to about 900 characters go along: the decisions that share words with the request in full, the others as a short list. The agent can read all of them.

**Holds for** changes where a point counts: only this request, this channel, or all your private channels. An agent can suggest all channels, but only you can choose it. A decision stays active after it was delivered once. The same sentence of a message is kept once, also when two agents take it down.

**Decisions** at the top of the **Rules** page shows all decisions that hold in the open channel. The line under the title counts them, for example **2 of 500**. **Remove** takes one away; agents then no longer get it. **Earlier decisions** at the end lists those that a newer one replaced. **Bring back** makes one count again.

![The decisions of a channel with their count, and an earlier one that was replaced](../images/expectations-decisions.png)

A decision is your own words from a message. A [rule](jobs.md) is an instruction you accept or write yourself, and agents have to follow it. Use a rule when something must always hold.

## What happens to them

- Delete a message, and the points from it are deleted too.
- **Clear chat** removes the points of finished requests. Decisions for later work stay.
- Rename a channel, and its points move along. Delete a channel, and they are deleted, also those that held in all channels.
- They are stored in `expectations.json` with your other WingsDesk data on this computer. See [Privacy and data storage](privacy.md).

## Limits

- Team requests and job points stay in separate records on this computer under `task-ledgers`. Other computers do not share this list. Private decisions stay private.
- Team and job messages support task points. Include the channel and job number when asking an agent to check job evidence.
- An agent decides what it takes down. If it forgets, WingsDesk groups outstanding requests in a private reminder. It can still miss a point, word "when it applies" badly, or miss that you changed an earlier decision. Look at the line, and correct it with **Not what I meant** or **Undo**.
- **Export** in Settings doesn't include them yet.
- A channel keeps up to 500 decisions and 1500 points. **Decisions** shows the count, for example “198 of 500”, and says so when little room is left. A decision that changes an earlier one always fits.

## For agents

The `chat_expect` tool supports `no_work` (a reason in `proof` for an assigned question), `add` (take points down from a person's message), `report` (delivered, not_delivered or not_tested, with proof), `check` (a second look at another agent's report), `list`, `settle` (what a new point does to earlier ones: replaces, narrows or both hold), `replace` and `withdraw` (the person took a request back).
