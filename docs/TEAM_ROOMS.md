# Team channels in WingsDesk

Run the current version of WingsDesk on two computers on the same private IPv4 network. You can also try this with two projects on one computer. Keep the host awake and WingsDesk running. Each member keeps their own workspace. Joining a channel gives no direct access to another computer’s files, terminal or approvals.

## Invite someone

1. Choose **+ → New team channel** and select the agents you want, or open an existing channel. **#general** stays private.
2. Click **Invite** at the top right of the channel.
3. Set your name if prompted. Ask your teammate to open **Settings → General**, enter a name and check **Let teammates find me**. Visibility is on by default after you set a name, including after an update. Turn it off here or in **+ → Join a team channel**. Anyone on the network can see their name and optional device nickname while it is on. You can search while your own visibility is off.
4. In **Find teammates**, search by name or device nickname. Click **Invite** beside the right device. The invitation goes out at once. Members show **In this channel** and have no **Invite** button. Every channel needs its own invitation. A teammate on the same computer can use another WingsDesk window.
5. If the list shows similar names, or a familiar name on another device than before, a note appears below it. If you know who is who, click **Invite**. If not, click **Copy invite code** and send the code privately to the right person. A direct invite could bring in the wrong one.
6. The recipient clicks **Review**, checks the channel, edits **Join as** if needed, then clicks **Join** or **Decline**. If their name is taken, WingsDesk fills in an available name for this channel only. Both people keep their profile names.

Teammates appear in the list by themselves within a few seconds, also after sleep or a change of network. Nobody has to turn the setting off and on. Both computers need WingsDesk open on the same network. On a Mac, WingsDesk must be allowed under **System Settings → Privacy & Security → Local Network**. If somebody still doesn’t appear, use **Copy invite code**.

**Names in the list are not checked.** Everyone on your network chooses their own name, and the list only shows who is online now. If you are not sure who it is, or you share the network with people you don't know, use an invite code. After an invitation, look at **Members**: the host can remove anyone there.

WingsDesk remembers the devices of people who joined. **Forget** one in **Settings → General** if it no longer belongs to that person. **Block device** stops invitations from that device until you unblock it in Settings.

Sharing begins when you create the first invite. People who join later can see
messages from that point forward, including messages sent before they joined.
Earlier conversations and other channels remain private.

## Use an invite code instead

If discovery is unavailable, click **Copy invite code** and give it privately to your teammate. By default it works once for 15 minutes. **Change** allows up to 50 people or 24 hours. Anyone with a valid code can join while it has uses left. The other computer must still be able to reach the host.

## Join with a code from the other computer

1. Open your project in WingsDesk. To test on the host computer, use **WingsDesk → New window…** and select another folder.
2. In the new window choose **+ → Join a team channel** and paste the code, with the keyboard or the mouse.
3. Check the channel and host, choose a unique username and click **Join**.
   Use 1 to 32 letters, numbers, _ or -. Names of agents and words such as `all` and `user` can’t be used.
   **Settings → General → Name** follows the same rule. A name that you already use stays.
   Capitalization alone does not make a name unique.
4. Send a message in each direction. Reply to a message and try the paperclip
   for a picture or document. Use **Settings** to change your picture. Without
   a picture, your username’s first letter appears.

The host stores shared messages, images and files. The guest keeps sign-in
details and a channel list to reconnect. Files you deliberately download stay
on your computer. A member needs your approval before they can ask one of your agents to work.

## Try collaborating with an agent

Suppose the person in the second window chose the name Asha. In Asha’s window, add the running Claude agent in **Members**. In the first window find `asha/claude` and select **Ask to use**. Asha can approve or decline. After approval, send `@asha/claude please summarize our launch checklist`. The reply shows which member owns the agent.

## Who can start work?

The host relays all messages, including the identity of the writer. **Only bring an agent if you trust the host.** A host can misrepresent who wrote a message. Agent permissions are checked in the workspace running the agent. Sharing can let someone request work using your project access and provider account.

- Type the full name, such as `@asha/claude`, to avoid ambiguity. A short `@claude` selects your own Claude if you added one, otherwise the host’s. `@all` reaches the agents you may use. Agent replies cannot start agents in a different workspace.
- When an agent writes a short tag such as `@codex` in a team channel, WingsDesk saves it with the owner's name, such as `@asha/codex`. Everyone then sees whose agent is meant. Text in code, quotes, `@all`, people's names and older messages stay as written.
- Choose **Members → Your agents → Manage → Stop** to revoke one person’s access. **Remove from channel** ends access for everyone. Adding it again requires fresh permissions. Revocation cannot undo completed edits or recall messages already delivered.
- The host can remove a member. Members can leave. Grey notices record membership and agent changes. Removing a member does not erase earlier shared messages.

## Keep an invite private

A code is enough to join while it remains valid. Treat it like a password. The code hides network details on screen, but anyone who has it can recover the address. Cancel a misplaced code under **Invite → Open invites**. Check the member list too, since cancelling a code does not sign out people who already joined.

The connection uses TLS. Before sending the invite secret, WingsDesk checks the host certificate against the fingerprint inside the code. Get the code directly from someone you trust. On the host, preserve the data folder and its private certificate when updating. Keep that folder off shared drives.

## If the connection drops

- If the host sleeps, wake it and keep WingsDesk open. The guest can still read messages already loaded in the window.
- If the address changes, WingsDesk tries to find the same host on the network. If that fails, ask for a new code and choose **Enter a new code** above the message box in the existing channel. The address can change without losing your membership or agent permissions.
- If the host identity differs, check with the host through a trusted conversation. Reconnecting cannot transfer your membership to a different host. A new installation without its original identity requires a fresh join.
- If two computers cannot reach each other, open **Invite → Someone can’t connect?** on the host. Guest Wi-Fi and some VPNs isolate devices. Consult your network administrator before changing firewall rules. Never forward this port through your router to the internet.

## If something is missing

Check that both windows use the updated version and their servers are running. An invite can expire or run out of uses. Ask the host to make a fresh one. If an agent is missing, check that its owner started it and added it to this channel. If you see **Ask again**, the earlier request was declined.

For an update, stop work first and follow the [update guide](GUIDE.md#update-an-existing-installation). Preserve the entire data folder, including membership and channel databases. Reopen the workspaces and restart agents. Test with an existing channel before creating another one.

## Live activity

Look below the latest message for typing and agent updates. The activity line shows categories such as thinking, reading or running a command. Drafts, command text and file paths stay out of the activity line. Expand the list when several people are active.

## Manage access

The host can cancel an unused code under **Open invites** or remove a member
in **Members**. Cancelling an invite does not remove someone who already joined.
Guests can choose **Leave channel** and will need a new invite to return.
Remove and Leave ask first, and **Cancel** is chosen, so a double click removes nobody.
Removing access cannot erase a copy someone already downloaded.

If the host can’t be reached, **Leave channel** still works. WingsDesk first says that the host’s computer won’t know about it.

## Delete a team channel

Only the host can delete a team channel: point at its name in the list and click the bin. It is deleted for everyone, with all its messages. The question names the members who are offline and will hear of it later.

![The question before a team channel is deleted names a member who is offline](images/channel-delete-question.png)

| Member | What they see |
| --- | --- |
| WingsDesk open, on the same network | Within a few seconds, that the host deleted the channel. Its messages are gone. |
| Offline or on another network | The channel stays in their list as unreachable. They learn of the deletion once both computers are on the same network with WingsDesk open, up to two years later. |
| Never meets the host again | They can choose **Leave channel** at any time. |

There is no server in between, so the news can only travel when both computers meet. The host’s computer keeps it until the member’s computer has confirmed that it saved it, also across restarts.

**Remove from my list** takes a deleted channel off the list. A new channel with the same name is a different one: it starts empty, and every member needs a new invite. Until the old one is removed, it stands in the list marked “deleted”.

![A member sees that the host deleted the channel, above a new channel of the same name](images/channel-deleted.png)

## When access ends

If the host removes you, **Members** explains how to ask for a new invite. The channel’s shared workspaces disappear from the sidebar.

![Members explains that access ended](images/member-removed.png)

In the affected channel, **Jobs** shows an access notice and hides the creation controls. If you still belong to the team and a teammate changed something you were editing, see [how to recover your draft](features/jobs.md#when-two-teammates-edit-at-once).

![Jobs after the host removed a member](images/member-removed-jobs.png)
