# Skills

A skill is a set of instructions you use again and again, such as "how we review a pull request" or "release checklist". Give it a name, and write `#its-name` in a message when you want an agent to follow it.

A skill is text only. Nothing in it runs by itself. An agent reads it only when a message names it, and it still works within the permissions you gave it.

Open **All skills** to browse the cards. The jump-to-newest button stays with the chat. Select **Back to chat** to see your unread count again.

![All skills with six cards and a clear view of the page](../images/skills-full-page.png)

In a short window, WingsDesk can fold **Skills** to keep **Workspaces** in view. Select the **Skills** heading or focus it and press **Enter** to reopen it. A section folded automatically reopens when space returns.

![Skills between Jobs and Sessions in the left panel](../images/skills-sidebar.png)

## How to use it

1. In the left panel, click **+** beside **Skills** (below **Jobs**, above **Sessions**). In a narrow window, or with the channels in the top bar, use the star button at the top ([picture](../images/skills-narrow.png)).
2. Write a **Name** (small letters, digits and hyphens; spaces become hyphens as you type), one line of **Description** and the **Instructions** in Markdown. Choose **All channels**, or turn it off, type a channel name and pick it from the list. Repeat this for each channel where the skill can be used. It is the same field as in Rules. Click **Make skill**.
3. In a message, type `#` and the first letters. Skills appear in the list with the label **Skill**, next to workspaces, jobs and rules. You can also type the whole name yourself.
4. Use several skills in one message if you need them: `@claude #arduino-basics #weather-station-layout build the station`. The agent gets every skill that is named.
5. Click a `#skill` in a message, or a skill in the left panel, to read it in the middle. **← All skills** shows every skill.

![The Skills section in the left panel and All skills in the middle](../images/skills.png)

## All skills

**All skills** under the list in the left panel (or the Skills icon when the panel is folded) shows every skill as a card with its name, description, channels and author. Search finds words in the name, the description and the instructions, in any case. Long lists are drawn 100 cards at a time as you scroll.

Each card has **View**, **Edit** and **Delete**. Delete asks first; a deleted skill can't be brought back. Messages that named it keep their words.

If someone changes the skill in another window while you edit it, **Save** says so and keeps your words, so nothing is lost. A skill you have not saved yet waits for you when you leave the page: open **+** or **Edit** again and go on. **Cancel** throws it away. If the skill you are reading is deleted elsewhere, the page says so.

![One skill: its description, channels, author, Edit and Delete, and the instructions](../images/skill-view.png)

## Skills that agents suggest

When the same work is asked for again and again, an agent can suggest turning it into a skill. A **Skill Proposal** card appears in the chat. Click **Open in Skills**, then **Accept** to use it, or **Dismiss**. Until you accept it, no agent can use it. Agents never pick a skill on their own.

## For agents

The `chat_skills` tool has three actions: `list` (the skills of the channel, with their descriptions), `read` (the instructions of one skill) and `propose` (a suggestion that waits for a person). A message that names a skill tells the agent how to read it.

## Limits of this first version

- Skills belong to your private channels. Team channels don't have skills yet.
- Names: up to 64 characters. Description: up to 300 characters. Instructions: up to 100,000 characters.
- A skill is one text. Supporting files and skills from a workspace's `.claude/skills/` folder come later.
