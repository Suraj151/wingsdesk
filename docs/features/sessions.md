# Sessions

A channel is a room that stays open. A session is a meeting in it: agents work on one goal step by step, one at a time, and end with one result.

Use a session when a second opinion matters, for example for a review, a hard bug, a plan or a design choice. For a small fix or a quick question, ask one agent directly. A session needs several agent answers, so it takes longer and uses more of your limits.

## How to use it

1. Click **+** beside **Sessions** in the left panel. With channels in the top bar, click **New session** there.
2. Choose a card. It says what you get at the end.
3. Type the goal, fill in the fields below it and click **Start session**. Running agents are chosen for you.

![Choosing a session type and filling in its goal](../images/session-new.png)

4. Follow it in the channel. The bar at the top shows the step and whose turn it is.
5. Write a message at any time. The session goes on, and the agent whose turn comes next reads your message first. Tag an agent to ask it now.
6. The result is marked in the channel and listed under **Sessions → Results**. Open it to read it again or click **Make it a job**.

| Type | You get |
|---|---|
| **Code Review** | Problems with suggested fixes, checked by a second agent |
| **Planning** | An ordered plan with risks and open questions |
| **Debate** | A recommendation after both sides were argued |
| **Design Critique** | What to keep, what to change and why |
| **Bug Hunt** | The cause of a bug, the fix and proof that it works |
| **Build Together** | A small feature, built, tested and corrected |
| **Test Plan** | One ordered list of what to test |
| **Brainstorm** | The best three ideas with effort and first step |

## More options

**More options** is closed because most sessions don’t need it.

- **Who does what.** Choose an agent or yourself for each role. Two different agents check each other better than one that plays every role.
- **Workspace, job and rules.** Every agent of the session is told about them. The result is added to the job.
- **Channels to read first.** The agents read these channels as background. In a shared channel, members can read what the agents say about them.
- **A channel of its own.** The discussion gets a new channel. Only the result comes back to the channel you started from.

![More options with roles, a workspace and other channels](../images/session-options.png)

## While it runs

- **Pause** stops after the current answer. **Continue** goes on with it.
- **Ask again** sends the step to the agent once more, for example after a restart.
- **Skip turn** goes on without this answer.
- **End Session** stops it without a result.

## Design your own

Choose **Design your own**, say what you need and pick an agent. It proposes roles and steps in the chat. Click **Run**, **Save Template** or **Request Changes**. A saved type appears as a card. You can delete it in its form.

## Limits and details

One session runs per channel. Use a channel of its own for a second one. Sessions are started in your own channels, not in a channel that somebody else hosts. They continue after a restart of WingsDesk. Deleting a channel ends its session.

The built-in types tell agents never to commit or push. This is an instruction, not a lock. [Approvals](approvals.md) decide what an agent may really do.

## Troubleshooting

- **It waits for an agent for a long time.** Look at the agent’s terminal for a question, then click **Ask again** or **Skip turn**.
- **A session is running already.** End it first or tick the channel of its own.
- **No agent is running.** Choose **Workspace → Start agent**, then open the window again.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Jobs, rules and pins](jobs.md)
