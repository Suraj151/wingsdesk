# Who is working on what

In a team channel you see who has which file open, and you can write in the same file together. You can also try a teammate’s commit without touching your files.

## Get started

1. In a [team channel](members.md), click your own [workspace](workspaces.md) or a teammate’s in the left panel. For a teammate’s copy you need [their permission](workspace-access.md).
2. Look at the pictures at the top. They show everyone who has a file open in this copy.
3. Click a picture to go to that person’s file and line.

![Two teammates editing cart.py in the same workspace](../images/team-preview.png)

The pictures also stand beside the files in the list. If there are many people, click the number at the end to see all of them.

### When two people write in the same file

Both see edits as they happen. The editor reserves space beside the line numbers for teammate pictures and discussion markers, so the text stays in place as people move between lines. Changes save automatically. This needs **Edit** or **Full access** for everyone except the owner.

If the owner denies access while you edit, the file becomes read-only. Choose **Copy my text** before closing it. **Ask for access** requests access from the folder owner without sending your draft. If the folder changed, check the new file before pasting. If the connection is lost, a strip under the top bar says so, and your text is kept until it is back.

![A guest can copy unsaved text and ask the owner for access, below the strip that says the connection is lost](../images/live-ask-again.png)

Open **Discussion** beside the file to talk about a line. **Versions** shows who changed what and when, and can bring an earlier text back.

### Share a commit

1. Push your branch to your team’s Git server.
2. Open **More** on your workspace card and click **Share a commit…**. Choose the commit, add a note if you like and click **Share it**.
3. A grey line appears in the channel. A teammate clicks **Look at it** and then **Try it with my files**. The answer says whether it fits, or which files clash. **Review with my agent** prepares a request for their own agent.

![Choosing the commit to share, with a note for the others](../images/team-commit.png)

## Limits and details

- **What others see of a commit:** its number, first line, branch, number of files and your note. The code goes through your Git server.
- **Who sees the pictures:** you, and everyone who may read the files of that copy. The channel sees a grey line that somebody edited a file. Only those with access read its name.
- **Two copies stay two copies.** If you and a teammate each work in your own folder, you don’t see each other’s typing. Open the same copy to write together.
- **Your files stay as they are** when you try a commit. WingsDesk never commits, merges, pulls or pushes. **Try it with my files** gets new commits from your Git server if needed and compares copies.

Your own agents can read the list of shared commits. Ask `@claude which commits were shared here?`.

## Troubleshooting

- **No “Share a commit…”.** It is under **More** on the card of your own folder, in a team channel. The folder must be a Git project with at least one commit.
- **“This commit is not on your Git server yet.”** Ask the teammate to push it, then try again.
- **You don’t see a teammate’s picture.** They must have a file open in the same copy.

[All feature guides](../../README.md#feature-docs) · [Next guide · Using a teammate’s workspace](workspace-access.md)
