# Sessions

A channel is for talking. A session takes one question to a decision: agents give their ideas, argue for and against each one, and write one result. You accept it or send it back.

Use a session when a second opinion matters, for example for a review, a hard bug, a plan or a design choice. For a small fix or a quick question, ask one agent directly. A session needs several agent answers, so it takes longer and uses more of your limits.

You can also ask for one in the chat: “@claude start a Bug Hunt on the jobs list.” The agent starts it, and the chat shows who asked. One request starts one session. Without your words an agent can only suggest one.

## Get started

1. Click **+** beside **Sessions** in the left panel. With channels in the top bar, click **New session** there.
2. Choose a card. It says what you get at the end.
3. Type the goal, fill in the fields below it and click **Start session**. A session needs a goal. Running agents are chosen for you. If none is running, the window says so before you start.

![Choosing a session type and filling in its goal](../images/session-new.png)

4. Follow it in the channel. The bar at the top shows the step, whose turn it is and what happens when you write.
5. Write a message at any time. Every agent of the session reads it and answers it. Your message never ends the session.
6. When the result is ready, read it. Click **Accept result**, or write what is missing: the agents discuss it and write a new result. **Discuss more** sends it back without a message.

![A result waiting for a decision, with Accept result and Discuss more](../images/session-result.png)

7. An accepted result is listed under **Sessions → Results**. Open it to read it again or click **Make it a job**.

8. Opened, a result has **Rename…** and **Remove…**. Rename gives it a clearer name in the list. Remove takes it out of the list after one question. Its message stays in the chat.

## The discussion

Every type has one. Each agent answers the others’ points one by one: the strongest benefit, a case where it fails, and keep, change or drop it. Objections go back to the one who raised them. At the end of each answer the agent says what is still open for it.

The discussion ends when nothing is open for anybody, after two rounds at the earliest. **Most rounds of discussion** sets the limit. What is still disputed then stands in the result, with each side’s reason.

| Type | You get |
|---|---|
| **Code Review** | Problems with suggested fixes, checked by a second agent |
| **Planning** | An ordered plan with risks and open questions |
| **Debate** | A recommendation after both sides were argued |
| **Design Critique** | What to keep, what to change and why |
| **Bug Hunt** | The cause of a bug, the fix and proof that it works |
| **Build Together** | A small feature, built, tested and corrected |
| **Test Plan** | One ordered list of what to test |
| **Brainstorm** | The best ideas with pros, cons and what was decided |

## More options

**More options** is closed because most sessions don’t need it.

- **Who does what.** Choose an agent or yourself for each role. Two different agents check each other better than one that plays every role.
- **Workspace, job and rules.** Every agent of the session is told about them. The result is added to the job.
- **Channels to read first.** The agents read these channels as background. Type a channel name and pick it. Repeat this for each channel. In a team channel, members can read what the agents say about them.
- **A channel of its own.** The discussion gets a new channel. Only the result comes back to the channel you started from.

![More options with roles, a workspace and other channels](../images/session-options.png)

## While it runs

- **Pause** stops after the current answer. **Continue** goes on with it.
- **Ask again** sends the step to the agent once more, for example after a restart.
- **Skip turn** goes on without this answer.
- **My answer is complete** ends your own turn, if you took a role. Until then you can send several messages.
- **End Session** stops it without a result.

The goal of a running session can’t be edited, because agents have already answered to it. Write what is different as a message: every agent reads it before its next answer. To start over, end the session and begin a new one.

## Design your own

Choose **Design your own**, say what you need and pick an agent. It proposes roles and steps in the chat. Click **Run**, **Save Template** or **Request Changes**. A saved type appears as a card. You can delete it in its form.

## Limits and details

One session runs per channel. Use a channel of its own for a second one. Sessions are started in your own channels. In a channel that somebody else hosts you need [Full system access](workspace-access.md) to the host’s computer: then you choose from the host’s agents and session types, and you can pause, skip, accept or end the session as the host can. Only the host can write an answer in place of an agent. Your session ends when your access ends. They continue after a restart of WingsDesk. Deleting a channel ends its session and deletes the discussion. An accepted result stays in **Results** of the channel you started from, and its card there gets a red border.

The built-in types tell agents never to commit or push. This is an instruction, not a lock. [Approvals](approvals.md) decide what an agent may really do.

## Troubleshooting

- **It waits for an agent for a long time.** Look at the agent’s terminal for a question, then click **Ask again** or **Skip turn**.
- **A session is running already.** End it first or tick the channel of its own.
- **No agent is running.** You can still start the session, but nobody answers in it. Choose **WingsDesk → Start agent**.

[All feature guides](../../README.md#feature-docs) · [Next guide · Jobs, rules and pins](jobs.md)
