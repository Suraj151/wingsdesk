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
  without a channel holds in all own channels. Each shared channel has its own pair, kept by the host.
- Whether someone may do something is decided in `Channel`, on the computer that keeps the data. The page only hides
  what would be refused.
- Agents always run on their owner's computer. A shared channel can ask for work; it can never give an agent more access.

## In the window

```
ChannelData         where a channel's data lives and how to change it   (channel-data.js)
├─ JobBoard         jobs, unread counts, unsent text                    (jobs.js)
└─ RuleBook         rules and who may approve them                      (rules-panel.js)
```

There is one jobs panel and one rules panel. They show `board` and `ruleBook`, the objects of the open channel.
`channel-work.js` loads a shared channel's data and picks those objects when another channel is opened.

## Decisions

What the app's owner decided. Read this list before you build something, and check the new part against it.

| Decision | Checked by |
|---|---|
| Every channel has its own jobs, rules and workspaces. The left panel, the # list, the suggestions and what an agent is told show only what belongs to the open channel. A rule can be set to **All channels**. | `tests/browser/channel_scope.py`, `tests/test_rule_channels.py` |
| Scheduled messages, reviews, summaries and an open job belong to their channel too. All of it follows a new name. With a deleted channel its jobs move to #general as they are and its scheduled messages are paused there; the rest goes. A new kind of thing with a channel gets its line in `wingsdesk/server/channels.py`. | `tests/browser/channel_things.py`, `tests/test_channel_things.py` |
| Everything has its basic options where a person looks for them: add, open, rename, remove. What can't be undone asks once, with `askOnce` (ask-once.js). | `workspaces_panel.py`, `schedules.py`, `jobs_panel.py`, `rules_panel.py`, `session_channels.py`, `channel_manage.py` |
| People manage, agents work. The talk is in the channel; details open in the middle or beside it. | `side_lists.py` |
| @ is for people and agents, # for things. Nobody tagged means everybody. | `tags.py`, `recipients.py` |
| What needs a person is marked on the left, also while its list is closed. | `job_badge.py` |
| Useful now is a normal button. One step missing is grey, with that step beside it. What can't apply is hidden. | `workspaces_panel.py` |
| Members and their agents get nothing the owner of the files didn't allow. A workspace's path never leaves its computer. | `workspace_use.py`, `test_workspace_security.py` |
| Plain words and everyday examples. One text size for the middle and the sides. | `font_sizes.py` |
| It stays fast on a slow computer. | `speed.py` |

## Adding a feature

1. Put it at the highest level where it is true for everything below.
2. If it changes who may do what, add it to the permission check of `Channel` and test a member who may not do it.
3. Test it in an own channel, a hosted one and a joined one. The same test should run for all three.
