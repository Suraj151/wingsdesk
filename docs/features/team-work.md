# Who is working on what

In a shared channel, members can show what they are working on in a workspace. WingsDesk warns two people who change the same lines before they push, and lets you try a teammate’s commit without touching your files.

## How to use it

1. Link your folder to the [workspace](workspaces.md) in a [shared channel](members.md) and open **Workspaces**.
2. Click **Show what I’m working on…** and say in a few words what it is.
3. Check the preview. It lists exactly what the others will see. Click **Show it to the channel**.

![The preview of what the others will see](../images/team-preview.png)

Your card now follows your folder by itself. **Pause** and **Stop showing** are next to it.

### When two people change the same lines

Both see a note above the message box with the file and the lines. Changes to other lines of the same file give no warning.

![Two members are changing the same lines](../images/team-clash.png)

Click **Discuss** to prepare a message to the other person. Click **Not a problem** if you both know about it. The note comes back only if another file is affected, and goes away when the lines no longer overlap.

### Share a commit

1. Push your branch to your team’s Git server.
2. Click **Share a commit…**, choose it and add a note if you like.
3. A teammate clicks **Try it with my files**. The answer says whether it fits, or which files clash. **Review with my agent** prepares a request for their own agent.

![A shared commit that fits with the teammate’s files](../images/team-commit.png)

## Limits and details

- **What others see:** your words, the branch, file names, line numbers, and for a commit its number, first line and number of files. Never your code and never where your folder is.
- **What is left out:** names that look like keys or passwords, files Git ignores, lock files, `dist` and `node_modules`. Up to 300 files are listed and the rest are counted.
- **It pauses by itself** when you switch the branch or link another folder. Click **Show it again…** to agree to the new one.
- **Your files stay as they are.** WingsDesk never commits, merges, pulls or pushes. **Try it with my files** gets new commits from your Git server if needed and compares copies.
- **Timing.** Your folder is looked at about every 20 seconds, only while you show your work. A large project is looked at less often.
- Everyone in the channel sees a short grey line when somebody starts, stops, shares a commit or meets the same lines.

Your own agents can read the same overview. Ask `@claude is anyone changing the files you need?`.

## Troubleshooting

- **No buttons.** Link a folder to the workspace first. It must be a Git project.
- **“This commit is not on your Git server yet.”** Ask the teammate to push it, then try again.
- **No warning although both change a file.** Both must show their work. Both copies need a common commit, so fetch from your Git server if one of them is very old.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Using a teammate’s workspace](workspace-access.md)
