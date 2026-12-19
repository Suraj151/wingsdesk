# Shared channels in WingsDesk

**This version works between WingsDesk windows on one computer.** Keep the host
running while you try it. A spare laptop on the same Wi-Fi cannot use this invite. Each window uses its own workspace. Joining a channel
gives no access to the host’s repository, terminal or approvals.

## Invite someone

1. Choose **+ → New shared channel** and select the agents you want, or open an existing channel. **#general** stays private.
2. Click the member icons in the channel header. Choose **Invite people**.
3. Choose a username if prompted. The default link works once for 15 minutes.
   Choose **Change** to invite up to 50 people or extend the time to 24 hours.
4. Click **Copy invite link**. Give it only to the intended recipients. Anyone
   with a valid link can join while it has uses left.

Sharing begins when you create the first invite. People who join later can see
messages from that point forward, including messages sent before they joined.
Earlier conversations and other channels remain private.

## Join in a second window

1. Choose **Workspace → New window…**, select a different project folder and
   confirm **Open workspace**. You can use an empty folder for this test.
2. In the new window choose **+ → Join channel** and paste the link.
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

## If something is missing

Check that both windows use the updated version and their servers are running. An invite can expire or run out of uses. Ask the host to make a fresh one. If an agent is missing, check that its owner started it and added it to this channel. If you see **Ask again**, the earlier request was declined.

For an update, stop work first and follow the [update guide](GUIDE.md#update-an-existing-installation). Preserve the entire data folder, including membership and channel databases. Reopen the workspaces and restart agents. Test with an existing channel before creating another one.

## Live activity

Look below the latest message for typing and agent updates. The activity line shows categories such as thinking, reading or running a command. Drafts, command text and file paths stay out of the activity line. Expand the list when several people are active.

## Manage access

The host can cancel an unused link under **Open invites** or remove a member
in **Members**. Cancelling an invite does not remove someone who already joined.
Guests can choose **Leave channel** and will need a new invite to return.
Removing access cannot erase a copy someone already downloaded.
