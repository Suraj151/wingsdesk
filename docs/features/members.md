# Shared channels and members

Bring a teammate into one project conversation while each person keeps their local files and controls access to their own coding agents.

## How to use it

1. On the same private network, the host chooses **+ → New shared channel** and selects which agents to bring. The host can also share an existing channel other than `#general`.
2. Choose **Invite → Copy invite code** and give the code privately to the intended member. By default it works once for 15 minutes.
3. The teammate chooses **+ → Join channel**, checks the host and channel, picks a unique name and joins. To try both roles on one computer, use **WingsDesk → New window…** with another project.
4. In **Members**, choose **Allow to use** beside a teammate’s agent. Once the owner approves, try `@asha/claude can you check the release notes?`. The work happens in the owner’s workspace.
5. Under **Members → Your agents → Manage**, choose **Stop** for one person or **Remove from channel** to withdraw an agent.

![A teammate and their agent discussing a release in a shared channel](../images/shared-channel.png)

To work in a teammate’s files, see [Using a teammate’s workspace](workspace-access.md). To see who changes what, see [Who is working on what](team-work.md).

## Limits and details

The host must stay online. Shared history begins with the first invitation. New members can see earlier shared messages. Bringing an agent into the channel and allowing someone else to use it are separate decisions.

### Availability

Open **Settings → General → Your status**. With **Automatic**, a green dot means Active. After five minutes without interaction in WingsDesk, the dot turns amber for Away. Interaction in the app brings it back to Active. Hover over a person's picture to read their status.

You can also choose Active, Away, Busy (red), or Appear offline (grey). The choice stays on this computer until you change it. Busy leaves notifications on. Appearing offline changes the dot only. Other members can still see typing and messages. If a computer loses its connection, the other members may see its last status for about 40 seconds.

Only the status is sent to the channels you share. The app does not send which keys you pressed, what you clicked, or an activity log.

## Troubleshooting

- **Cannot join.** Confirm the host is running and the code still has time and uses left. Request a fresh code privately.
- **Cannot reach an agent.** Check the owner-qualified name, the agent’s connection and your permission in **Members**.
- **An invite went to the wrong person.** Cancel the code under **Invite → Open invites** and inspect the member list. Cancelling does not remove people already connected. See [shared channel administration](../TEAM_ROOMS.md).

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Who is working on what](team-work.md)
