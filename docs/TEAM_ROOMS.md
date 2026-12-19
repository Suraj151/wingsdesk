# Shared channels in WingsDesk

Run the current version of WingsDesk on two computers on the same private IPv4 network. You can also try this with two projects on one computer. Keep the host awake and WingsDesk running. Each member keeps their own workspace. Joining a channel gives no direct access to another computer’s files, terminal or approvals.

## Invite someone

1. Choose **+ → New shared channel** and select the agents you want, or open an existing channel. **#general** stays private.
2. Click **Invite** at the top right of the channel.
3. Choose a username if prompted. The default code works once for 15 minutes.
   Choose **Change** to invite up to 50 people or extend the time to 24 hours.
4. Click **Copy invite code**. Give it only to the intended recipients. Anyone
   with a valid code can join while it has uses left.

Sharing begins when you create the first invite. People who join later can see
messages from that point forward, including messages sent before they joined.
Earlier conversations and other channels remain private.

## Join from the other computer

1. Open your project in WingsDesk. To test on the host computer, use **WingsDesk → New window…** and select another folder.
2. In the new window choose **+ → Join channel** and paste the code.
3. Check the channel and host, choose a unique username and click **Join**.
   Capitalization alone does not make a name unique.
4. Send a message in each direction. Reply to a message and try the paperclip
   for a picture or document. Use **Settings** to change your picture. Without
   a picture, your username’s first letter appears.

The host stores shared messages, images and files. The guest keeps sign-in
details and a channel list to reconnect. Files you deliberately download stay
on your computer. A member needs your approval before they can ask one of your agents to work.

## Try collaborating with an agent

Suppose the person in the second window chose the name Asha. In Asha’s window, add the running Claude agent in **Members**. In the first window find `asha/claude` and select **Allow to use**. Asha can approve or decline. After approval, send `@asha/claude please summarize our launch checklist`. The reply shows which member owns the agent.

## Who can start work?

The host relays all messages, including the identity of the writer. **Only bring an agent if you trust the host.** A host can misrepresent who wrote a message. Agent permissions are checked in the workspace running the agent. Sharing can let someone request work using your project access and provider account.

- Type the full name, such as `@asha/claude`, to avoid ambiguity. A short `@claude` selects your own Claude if you added one, otherwise the host’s. `@all` reaches the agents you may use. Agent replies cannot start agents in a different workspace.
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
Removing access cannot erase a copy someone already downloaded.
