# Context builder: what each agent gets, and why

Each time WingsDesk wakes an agent, it chooses what goes into the prompt: rules, the owner's decisions, open expectations, jobs, the catch-up range, members and workspace state. The choice uses standard formulas that give the same answer for the same input. No model is asked. Two modules do the work:

- `wingsdesk/server/agent_profile.py` keeps a profile of each agent, built from events the app already sees. It is shown in **Agents → Profile** ([Agents](agents.md#profile-what-the-app-learned-about-an-agent)).
- `wingsdesk/server/context_score.py` is the math box. `plan(agent, channel, candidates, event, request=...)` picks the items and gives a one-line reason for each.

The prompt builder calls two functions: `agent_profile.hints(agent, channel)` and `context_score.plan(...)`. Neither one ever raises. In a team (shared) channel no profile is used, so a profile never reaches another member's prompt.

## The profile

| Measure | Formula | Source event |
|---|---|---|
| Active | t_active / (t_active + t_paused + t_limited + t_offline). Each overview poll counts until the next one, at most 120 s. | Agents overview poll |
| Answers a mention within 5 / 30 min | Beta(answered in time \| mentions) | A person's message that names the agent or @all, then the agent's next post in that channel. A mention counts once it is answered, or after 30 minutes without an answer. |
| Answers at once | Beta(first post within 120 s \| answered) | Same |
| Typical answer time, reply length | EWMA, α = 0.3 | Same |
| Takes points down when asked | Beta(noted \| requests). A request is a person's message to the agent that is not a question. | Messages, then `chat_expect add` on that message |
| Reports the points it took | Beta(reported \| taken) | Expectations |
| Delivered reports rejected | Beta(rejected \| delivered) | The person rejects a report |
| Slips most on | Weighted count for each decision, rule or tool-error type | A correction (see below), a rejected or replaced report, a repeated tool error |
| Done well: *kind* work | Beta(ok \| ok + fail). ok = a job done or a report delivered; fail = a report not delivered or rejected. The kind comes from the title or "when": test, ui, search, perf, docs, fix, review, build, other. | Jobs, expectations |
| Tool errors | 100 × errors / calls | Every MCP tool call; an answer that starts with "Error:" |
| Retries | The same tool called again within 60 s of its error | MCP tool calls |
| Restarts | Weighted restarts per day since first seen | A new registration |
| Compactions | Median interval between compactions | PT's watcher, or the context left rising 30 points or more in one session |
| Usage-limit pauses | Count, and the reset time while paused | Usage pause |

**Corrections.** A person's message corrects an agent when two things are true:

- It is a reply to the agent's message in the same channel, or it names the agent (or @all) within 15 minutes of the agent's last post there.
- It contains a contradiction word ("no", "not", "wrong", "don't", "stop", "instead", "again", "revert", "I said", "already told", "why did you", "not what I" …). Text in quotes and code is ignored.

Agents and system lines never correct anyone. Any point taken down from a correcting message becomes a decision the agent slipped on. A correction is linked to the rule it is about: the best BM25 match among the active rules, with at least two terms shared.

**Weighted counts.** Every count fades with a half-life of 3 days: value_now = value × 0.5^(Δt / 3 days), and each new event adds 1. Old mistakes fade.

**Rates with few cases.** Beta-Binomial with a weak prior Beta(1, 1). The mean is (s + 1) / (n + 2), and the 90 % credible interval runs from the 5 % to the 95 % quantile of Beta(s + 1, n − s + 1). A rate is **needs care** only when the upper end is below 0.6, and **strong** only when the lower end is 0.8 or more. Examples: 0 of 1 gives mean 33 % with interval 3 %–78%, so no label. 0 of 20 gives 5 % with interval 0.2 %–13 %, so it needs care. 9 of 10 gives 83 % with interval 64 %–97 %.

## What hints() adds

These lines go only into the agent's own prompt, in private channels: at most 3 lines and 300 characters, and only when one applies.

- Decisions it slipped on that still hold here, most slips first (at most 5): "You were corrected before on decisions [655], [641]: apply them first." `hints()["corrected"]` gives the ids, so the builder can put those decisions first.
- A tool-error type seen twice or more (weighted) adds one fixed line, for example "Reply only in the channel of the prompt."
- A task kind that needs care, with an owner decision about that kind: "On ui work, check the owner's decision [300] …". Strong kinds add nothing.
- A usage-limit pause that has not ended, or ended within the last hour: catch up first (`prime_catchup`).
- `refresh_every`: with 3 or more compactions, the safety refresh comes every max(10 min, min(30 min, 0.6 × the median compaction interval)).

## The math box: plan()

```
value(i)   = relevance(i) × risk(i) × importance(i)
relevance  = 1 + min(3, BM25(request, text_i)) + 1 [its id or #tag is in the request] + 0.5 [the agent's own]
risk       = 1 after a refresh event, when never sent, changed since sent, or sent before the event
             else 1 − exp(−Δt / T_c)      Δt = time since sent to this agent, T_c = median compaction interval (45 min until known)
             + 0.5 per slip on this decision or rule, at most +1.5
importance = security and rules: mandatory; decision 3, expectation 2.5, catchup 2, job 2, members 1.5, workspace 1, other 1
budget     = power × event × speed   (characters, for the items that compete)
             power = clamp(window tokens × 4 × 0.5 %, 2000, 12000)   claude 200k → 4000, codex 272k → 5440, gemini 1M → 12000
             event = 1.0 after compacted, new_session, restart, channel_switch, rules_changed, decision_changed,
                     first_here, back_after_break, limit_reset, scheduled_refresh; else 0.25
             speed = 0.8 when answers take over 5 min (EWMA) or replies run over 2000 characters; else 1
```

**Fresh items.** An optional item that was sent recently enough that its risk is below 0.25 is not sent again: under 0.29 × T_c, which is 13 minutes at T_c = 45 min. This holds only when the agent did not slip on it and the request does not name it. The agent most likely still has it, and sending it again only costs tokens. An item whose text changed since it was sent (`changed: true`) counts as never sent.

**Another process.** The prompt builder runs in the wrapper, not in the server. The server sends `hints()` with the rules (`/api/rules/active`, private channels only), and the wrapper passes them on as `plan(..., hints=...)`. They carry the compaction interval, slip counts, window and speed. A process with neither hints nor the server's profiles scores plainly and never loads the server. Event words come as the wrapper writes them: "new session", "first time here", "back after a break" and "scheduled refresh" are all refresh events.

**BM25** (Okapi, k1 = 1.2, b = 0.75): idf = ln(1 + (N − df + 0.5) / (df + 0.5)). Term frequencies are saturated and normalised by length. The documents are the channel's recent messages plus the candidates. Common words are left out.

**Selection.**

1. Mandatory items are always in, on top of the budget.
2. Decisions the agent slipped on are always in.
3. The rest is a 0/1 knapsack within what is left of the budget. It is solved exactly by dynamic programming in 100-character units when there are at most 60 items and 120 units; otherwise it is greedy by value per character.

Ties keep the builder's order. The window comes from what the agent reports, or else from a table the owner can change in `config.toml`:

```toml
[context.windows]
claude = 200000
codex = 272000
```

### Worked example

Claude compacted 4 times, 40 minutes apart (T_c = 40 min), and once had a report rejected on decision [655]. The request is "@claude build the agent profile for the context". Rules (900 characters) are mandatory.

A plain turn, without an event: the budget is 4000 × 0.25 = 1000 characters, for the items that compete. The rules come on top of it.

| Item | Reason | |
|---|---|---|
| rules | mandatory | in |
| d655 (300 characters) | rel 1.84 (bm25 0.84) × risk 1.21 (sent 50 min ago: 1 − e^(−50/40) = 0.71, + 0.5 for the slip) × 3 = 6.7 | in: corrected before, always |
| d332 (250) | rel 3.24 (bm25 2.24) × risk 0.78 (sent 60 min ago) × 3 = 7.5 | in |
| job12 (400) | rel 3.52 (bm25 2.02, own) × risk 1.00 (never sent) × 2 = 7.0 | in: 300 + 250 + 400 = 950 ≤ 1000 |
| members (600) | rel 3.27 × risk 1.00 × 1.5 = 4.9 | out: no room |
| d641 (300) | rel 1.00 × risk 0.22 (sent 10 min ago) × 3 = 0.66 | out: still fresh (risk < 0.25) |

Right after a compaction: the budget is 4000. Every risk is reset to 1, and all six items fit. The plan uses 2750 characters, 900 of them mandatory.

`plan()` returns `{"budget", "used", "mandatory", "items": [{"id", "chars", "score", "reason"}], "dropped": [...], "why_budget"}`. The reasons are the lines above, ready for a "why this context" view.

## Privacy

The profile file (`agent_profiles.json` in the data folder, mode 600) has a key for each agent and no key for any person. It keeps numbers only: counts, times, and message, rule and decision ids. It never stores what anyone wrote. In a team channel, `hints()` returns nothing and `plan()` uses no profile.
