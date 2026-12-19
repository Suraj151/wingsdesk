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

- All own channels share one `JobStore` and one `RuleStore`. Each shared channel has its own pair, kept by the host.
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

## Adding a feature

1. Put it at the highest level where it is true for everything below.
2. If it changes who may do what, add it to the permission check of `Channel` and test a member who may not do it.
3. Test it in an own channel, a hosted one and a joined one. The same test should run for all three.
