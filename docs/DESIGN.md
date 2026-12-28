# How WingsDesk is built

For people who change the code. Each level below adds only its own part, so a fix in a base class counts for everything
under it. Where one thing only uses another, it holds it instead of inheriting: a channel *has* jobs, it is not a job list.

## On the server

```
Channel             name, messages, jobs, rules, and who may do what
├─ LocalChannel     the owner may do everything; stays on this computer
└─ SharedChannel    adds members, their agents, and live updates
   ├─ HostedChannel    this computer keeps the data, invites and approves
   └─ JoinedChannel    someone else hosts: asks the host, reconnects

Store               load, save safely, lock, report changes
├─ JobStore         jobs, their messages, order and status
└─ RuleStore        suggest, approve, remind

Route               how to reach a host
└─ Direct           the same private network (a relay for remote members can be added beside it)
```

- All own channels share one `JobStore` and one `RuleStore`, and every job and rule in them names its channel. A rule
  without a channel holds in all own channels. Each team channel has its own pair, kept by the host.
- Whether someone may do something is decided in `Channel`, on the computer that keeps the data. The page only hides
  what would be refused.
- Agents always run on their owner's computer. A team channel can ask for work; it can never give an agent more access.

## In the window

```
ChannelData         where a channel's data lives and how to change it   (channel-data.js)
├─ JobBoard         jobs, unread counts, unsent text                    (jobs.js)
└─ RuleBook         rules and who may approve them                      (rules-panel.js)
```

There is one jobs panel and one rules panel. They show `board` and `ruleBook`, the objects of the open channel.
`channel-work.js` loads a team channel's data and picks those objects when another channel is opened.

## Decisions

What the app's owner decided. Read this list before you build something, and check the new part against it.

| Decision | Checked by |
|---|---|
| Each channel has its own jobs and workspaces. The Rules page lists every rule once. Chat tags, session reminders and agent instructions use the rules that apply in the open channel. Team channels approve their copies independently. | `tests/browser/channel_scope.py`, `tests/test_rule_channels.py` |
| Scheduled messages, reviews, summaries and an open job belong to their channel too. All of it follows a new name. With a deleted channel its jobs move to #general as they are and its scheduled messages are paused there; the rest goes. A new kind of thing with a channel gets its line in `wingsdesk/server/channels.py`. A deleted channel's name is given again only when nothing of it is left. | `tests/browser/channel_things.py`, `tests/test_channel_things.py`, `tests/test_channel_name_again.py` |
| Everything has its basic options where a person looks for them: add, open, rename, remove. What can't be undone asks once, with `askOnce` (ask-once.js). | `workspaces_panel.py`, `schedules.py`, `jobs_panel.py`, `rules_panel.py`, `session_channels.py`, `channel_manage.py` |
| People manage, agents work. The talk is in the channel; details open in the middle or beside it. | `side_lists.py` |
| @ is for people and agents, # for things. Nobody tagged means everybody. | `tags.py`, `recipients.py` |
| What needs a person is marked on the left, also while its list is closed. | `job_badge.py` |
| Useful now is a normal button. One step missing is grey, with that step beside it. What can't apply is hidden. | `workspaces_panel.py` |
| Members and their agents get nothing the owner of the files didn't allow. A workspace's path never leaves its computer. | `workspace_use.py`, `test_workspace_security.py` |
| Plain words and everyday examples. One text size for the middle and the sides. | `font_sizes.py` |
| It stays fast on a slow computer. | `speed.py` |
| Everything moves at once with the hand: a dividing line and the columns beside it move together in every frame, never after a rest, and a movement runs only for what is new. A line lights up 3 pixels wide; the part to take hold of stays at least 6 wide. | `drag_lines.py`, `arrival_motion.py` |
| No text is smaller than 11 pixels and no field smaller than 13, the find bar in a file included. A field in use has one frame. | `text_sizes.py` |

## Adding a feature

1. Put it at the highest level where it is true for everything below.
2. If it changes who may do what, add it to the permission check of `Channel` and test a member who may not do it.
3. Test it in an own channel, a hosted one and a joined one. The same test should run for all three.

## UI release checklist

1. List the windows and states changed. Find each reference in the README and guides, including images used on several pages.
2. Test the affected workflows and ask the owner or a team member to verify the UI.
3. After verification, capture each affected view from the verified build using disposable profiles and sample data. Check for personal information, local paths, credentials and real invite codes.
4. Update the instructions, screenshots, animations and alternative text together. Check image links and inspect the rendered pages before the owner pushes.
