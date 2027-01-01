# Team channels and members

## Get started

1. On the same private network, the host chooses **+ → New team channel** and selects which agents to bring. Leave every box unchecked to start alone. Closing **Invite people** keeps your selection. You can add agents later in **Members**. The host can also share an existing channel other than `#general`.
2. Teammates are visible by default after setting a name. They can turn off **Let teammates find me** in **Settings → General** or **+ → Join a team channel**. To invite someone later, click **Invite** beside **Members** at the top right. In narrow windows, look for the person with a plus sign. Only the host sees this button. Search by name or device nickname.
   - If you see duplicate names, an unfamiliar device or no match, use [**Copy invite code**](../TEAM_ROOMS.md#use-an-invite-code-instead). Send the code privately to your teammate. They enter it under **+ → Join a team channel**.
   - For a nearby invitation, click **Invite** beside the right device. Follow the [device verification steps](../TEAM_ROOMS.md) when prompted.
3. The teammate checks **Join as** and clicks **Join**. If the name is taken, WingsDesk fills in a free name for that channel only.
4. In **Members**, choose **Ask to use** beside a teammate’s agent. Once the owner approves, try `@asha/claude can you check the release notes?`. The work happens in the owner’s workspace.
   - When an agent writes a short tag such as `@codex`, WingsDesk saves the full name, such as `@maya/codex`, so everyone can tell whose agent is meant.

     ![An agent's short tag saved with the owner's name](../images/shared-agent-tags.png)
5. Under **Members → Your agents → Manage**, choose **Stop** for one person or **Remove from channel** to withdraw an agent.

![Invite beside Members in the channel header](../images/invite-button.png)

![A teammate and their agent discussing a release in a team channel](../images/shared-channel.png)

To work in a teammate’s files, see [Using a teammate’s workspace](workspace-access.md). To write in one file together, see [Who is working on what](team-work.md).

## Manage agents in one channel

Open **Members → Your agents** in a private or team channel. **Remove** takes an agent out of that channel and leaves it running elsewhere. **Add** puts it back. If you mention an excluded agent in a private channel, use **Add** above the draft before sending.

Private channels initially include all agents. Once you remove one, only agents on that channel’s list are included. Add new agents explicitly, even if the list is empty.

In a team channel, the host can remove a person or an agent. A member sees **Removed by the host** until the host allows the agent back. Restoring it still requires its owner to offer the agent and approve access.

If WingsDesk can't open the file of the team channels when it starts, it says that team channels are off. Until the next start only the agents you had added to a team channel can work there, and you can't change them. If WingsDesk does not know which ones those were, no agent is in that channel until you add one.

## Invite a teammate

Bring a teammate into one project conversation while each person keeps their local files and controls access to their own coding agents.

## Limits and details

The host must stay online. Shared history begins with the first invitation. New members can see earlier shared messages. Bringing an agent into the channel and allowing someone else to use it are separate decisions.

### Availability

Open **Settings → General → Your status**. With **Automatic**, a green dot means Active. After five minutes without interaction in WingsDesk, the dot turns amber for Away. Interaction in the app brings it back to Active. Hover over a person's picture to read their status.

You can also choose Active, Away, Busy (red), or Appear offline (grey). The choice stays on this computer until you change it. Busy leaves notifications on. Appearing offline changes the dot only. Other members can still see typing and messages. If a computer loses its connection, the other members may see its last status for about 40 seconds.

Only the status is sent to the channels you share. The app does not send which keys you pressed, what you clicked, or an activity log.

### What other people's agents do

Every member sees the status of every agent in a team channel, whatever its owner allows them to do with it. The words are the ones its owner reads: **Ready**, **Working**, **Running a command** (and the other kinds of work, for work asked for in this channel), **Waiting for its owner's approval**, **Usage limit reached · Paused until 27 Dec 04:03**, **Sign-in needed**, **Billing problem**, **Stopped with an error**, **Context full**, **No recent signal** and **Offline**.

You see it below the newest message when the agent works there or is held up, as the dot on its picture (green: working, amber: it waits for its owner, red: it can't work now, grey: ready or offline), when you point at the picture, and beside its name in **Members**. When you tag an agent that is paused, the note under the message field says until when.

Only the status, the time it began and the end of a pause leave the owner's computer. File names, commands, questions, error texts, the model and the account stay there. If that computer has an older WingsDesk, an agent without work in the channel is shown as **Online**, and one that is held up as **On hold**, because the older version does not say why. Update WingsDesk there to see more.

## Troubleshooting

- **Cannot join.** Confirm the host is running and the code still has time and uses left. Request a fresh code privately.
- **Cannot reach an agent.** Check the owner-qualified name, the agent’s connection and your permission in **Members**.
- **An invite went to the wrong person.** Cancel the code under **Invite → Open invites** and inspect the member list. Cancelling does not remove people already connected. See [team channel administration](../TEAM_ROOMS.md).

[All feature guides](../../README.md#feature-docs) · [Next guide · Who is working on what](team-work.md)
