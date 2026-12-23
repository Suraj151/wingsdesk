# What you expect

When you ask for something or decide something, an agent takes down what you expect, in your own words. Later you see what came of it, and other agents get your decisions when they start work. You don't have to set anything up.

## The line under an answer

Under the answer to your request stands one line, for example **2 of 3 points delivered · 1 not tested**. Until there is an answer, the line stands under your own message. Questions and small talk have no line.

Click the line to see each point:

- **Your words**, quoted from your message. WingsDesk refuses words you didn't write.
- **The result**: *Delivered*, *Not delivered*, *Not tested* or *Open*. An agent can only say *Delivered* together with what it did to see it.
- **Checked by a second agent**, when another agent compared the result with your words and tried it.

![The line under an answer, opened: your words, the result and the proof](../images/expectations.png)

**Not what I meant** marks a point as not delivered. Add a few words if you like. The next agent reads them.

## Decisions for later work

Some points hold for longer than one request, for example "wherever we choose a channel, I want to type its name". The agent marks them for the channel. When an agent starts work in this channel later, it gets these decisions, also when the new request is about another page. Up to about 900 characters go along: the decisions that share words with the request in full, the others as a short list. The agent can read all of them.

**Holds for** changes where a point counts: only this request, this channel, or all your private channels. An agent can suggest all channels, but only you can choose it. A decision stays active after it was delivered once. When you decide something new, the agent links the new point to the old one, and the old one stops.

**Decisions** at the top of the **Rules** page shows all decisions that hold in the open channel. **Remove** takes one away; agents then no longer get it.

![The decisions of a channel](../images/expectations-decisions.png)

A decision is your own words from a message. A [rule](jobs.md) is an instruction you accept or write yourself, and agents have to follow it. Use a rule when something must always hold.

## What happens to them

- Delete a message, and the points from it are deleted too.
- **Clear chat** removes the points of finished requests. Decisions for later work stay.
- Rename a channel, and its points move along. Delete a channel, and they are deleted, also those that held in all channels.
- They are stored in `expectations.json` with your other WingsDesk data on this computer. See [Privacy and data storage](privacy.md).

## Limits

- Private channels only. Team channels and agents that work for a guest can't see or make points.
- Messages in a channel only. In a job, agents get the decisions, but nothing is taken down from job messages yet.
- An agent decides what it takes down. If it forgets, WingsDesk reminds it once for each request. It can still miss a point, or word "when it applies" badly. Look at the line, and correct it with **Not what I meant**.
- **Export** in Settings doesn't include them yet.
- A channel keeps up to 200 decisions and 500 points.

## For agents

The `chat_expect` tool: `add` (take points down from a person's message), `report` (delivered, not_delivered or not_tested, with proof), `check` (a second look at another agent's report), `list` and `replace`.
