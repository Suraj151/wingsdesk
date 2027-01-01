# Using a teammate’s workspace

In a team channel you can ask for access to another member’s copy of a project. Its owner decides what you may do and can change or end it at any time.

## Get started

1. Both join the same [team channel](members.md). The owner links a folder to the [workspace](workspaces.md).
2. Open **Workspaces**. Teammates’ copies appear under the workspace as `maya/shop`. Click **Ask for access**. The card then says **Waiting for maya to give permission.** The request waits until the owner’s app has it, also if that app was closed or no window was open. It is kept for up to seven days.
3. The owner sees the request above the message box, clicks **Choose access…** and selects one of these:

| Access | What the teammate can do |
|---|---|
| **Read only** | Look at the files. |
| **Suggest edits** | Send changes. Nothing is written until the owner accepts it. |
| **Edit** | Create and change files, together with the owner and the others. It is saved straight away. Deleting is off. |
| **Full access** | The same, and files can be renamed and deleted too. The owner has to confirm a warning first. |
| **Full system access** | Everything your account can do on this computer: all files, a terminal at any time, and orders to your agents. See [Full system access](#full-system-access). |

![The owner chooses what a teammate may do, with a sentence that explains the choice](../images/workspace-access.png)

4. The card shows what you may do, for example **Permission given: Edit**. Click **Open files** and pick a file. With **Edit** or **Full access** you type straight into it. It is saved by itself, and everyone who has the file open sees it.
5. With **Suggest edits**, click **Suggest a change**, edit the text, say what you changed and click **Suggest to maya**. The owner clicks **Look at it**, then **Accept or decline…**. Red is the old text and green is the new text. Each file can be accepted or declined separately.

Your own agent can do it as well. For example, ask `@codex fix the total in maya/shop and explain the change`.

![The owner reviews a teammate’s changes line by line](../images/workspace-review.png)

## Copy a file between computers

In **Workspaces**, choose **Copy file…** beside the member’s copy. Both computers must have the workspace linked and the destination must grant Full access. Enter a relative path in your own folder and choose **Compare**. Choose **Copy file** for a new file or **Replace file** to overwrite the other copy. If either file changes, compare again.

![Compare a file before replacing it](../images/workspace-copy.png)

Text and binary files up to 32 MiB can be copied. Matching blocks stay on the receiving computer. An interrupted upload leaves the old file in place. Check the result with **Compare** if the connection drops while saving. The owner can review or undo a copy like other direct changes.

## Limits and details

### The files window

**Open files** opens the same window for everybody: for your own folder, for a teammate’s copy and in private channels.

- **Files.** The files and folders are on the left, those changed since the last commit below them. Click a folder to open it. Double-click a file to keep its tab open. **Ctrl+P** goes to **Find a file**: it also finds files in folders you never opened. **Search**, or **Ctrl+Shift+F**, looks in all files.
- **A large workspace.** A folder of any size opens, also one with many Git submodules, `node_modules` or build folders. Only the folders you open are read, one by one, and only those are checked for changes again. A folder with very many entries comes in parts; after 50,000 entries the list says so, and **Find a file** finds the others. A submodule, or a repository of its own inside the workspace, has its own folder icon; point at it to read its name. Files that Git ignores, Git's own folders, links and hidden files are never shown. Changed files get **M**, **A** or **D**, and a folder with changes in it a dot. In a very large project Git may need a moment: the files come at once, the marks a little later. **Find a file** and **Search** look for a few seconds and show what they found first; type more letters for the rest.

![A large workspace: folders open one by one, a submodule with its own icon, dots on folders with changes](../images/workspace-large.png)

- **New, renamed and deleted files.** Click the **New file** icon, or right-click a file for **New file**, **Rename** and **Delete**. You see only what you may do. A renamed file keeps its discussion and its versions. If an open file is deleted, its tab says so, and goes on by itself when the file is there again.
- **Saving.** What you type is saved by itself. **Saved** appears only when the owner’s app has the text; otherwise the line says what isn’t saved and why. If the connection is lost, keep the window open: new text is not saved until the connection is back. Closing a file, the window or WingsDesk asks first while text or a discussion draft isn’t sent. If access ends, choose **Copy my text** before closing the file. **Ask for access** sends the owner a request without sharing your draft. If the folder changed, check the new file before pasting.
- **Who is here.** Pictures at the top, in the file list and beside the lines show who is where. Click a picture at the top to go to that person.
- **Chat** opens the conversation on the far right, with the file tree on the left and the editor between them. Each chat message shows its #number in shared and private channels. Drag the divider to resize the chat, and **Hide chat** gives the files the whole width again. **Ask an agent** opens the chat for your question and writes the file and the selected lines into the message box.
- **Preview** uses the full editor width for Markdown and updates as people type. Scroll a wide table or code block sideways without moving the rest of the document. Images appear as descriptions. Click a local file link to open it in the workspace.
- **Changed files** follows the repository containing the selected folder or file, including nested submodules. **Staged** lists changes in the Git index. **Unstaged** lists working copy changes and new files. A file you edit after staging appears in both groups and counts once in the total. Click **All** to return to the workspace repository.

![Firmware changes grouped by Git state beside a full-width Markdown preview](../images/workspace-preview.png)

These four views are available for every file. Markdown files also have **Preview**.

| View | What it shows |
|---|---|
| **File** | The text. **Saving…**, **Saved** or **Read only** stands above it. |
| **Changes** | What changed since the last commit. Removed lines are red, new ones green. |
| **Discussion** | Messages about the file. Select text first to write about those lines. **Reply to thread** answers, **Mark done** closes it. Type `@` for a person or an agent and `#` for a tag. |
| **Versions** | Earlier texts, with the time and who wrote them. **Bring this version back…** puts one into the file for everyone. The text of now stays in the list. |

Everyone who may read the file can write in its **Discussion**. Only the person who started a discussion, the owner of the workspace and a person with Full system access can use **Mark done** and **Reopen**. A closed discussion shows who closed it. Who is named with `@` gets a message in the channel. A notice says who gets none: somebody who may not open the file, or an agent you may not ask. A click on its tag opens the discussion. Up to 60 versions of a file are kept, from the first change made in WingsDesk.

Colours follow the file name. Click **Find** at the bottom to search in the open file. The arrow beside a line number hides or shows a block. Ctrl+Z takes back your own typing. Ctrl+[ and Ctrl+] change the indentation. On a Mac use Command in place of Ctrl. Tab moves to the next control.

**Choosing a workspace in chat**

Type `#` and search by owner or workspace. Click a row or use the arrow keys and Enter. You can name both copies in one message, for example `Compare #Maya/shop with #Sam/shop`. The **#** beside a copy in the left panel selects that copy too.

![Two workspace owners in the chat picker](../images/workspace-mentions.png)

Add `/` to browse files, for example `#Sam/shop/src`. An explicit owner stays selected even when you address another person with `@`. A workspace mention does not grant access. Each reader can open only what the owner allows in that channel.

For a name without an owner, such as `#shop/src`, the file picker still uses the person or agent you address with `@` when available.

**Suggestions and answers**

The card says how many of your changes still wait for the owner. After you send one, the file has a button **Your suggestion of 14:05**, for example. It shows the text you sent. The button stays until the text is taken over or you load WingsDesk again. What happened stands in the channel as short grey lines. The owner opens a suggestion from its line with **Look at it**. Many lines of one kind in a row become one.

The answer to a suggestion appears above the message box of the person who sent it, with the owner’s words. **Edit again** opens a declined change with the text that was sent. If the owner wrote a reason, it also stands in the file’s **Discussion**.

**See what changed** shows the owner accepted suggestions, what a teammate’s agent wrote, and files that were created, renamed or deleted. Click **Seen** when you have read it. What people type in the files window is in **Versions** only.

If the permission changes while a suggestion waits, the suggestion is not written. Its sender is told and can send it again.

If the host of the channel goes back to an older copy of its data, a request or a change that waited there can arrive a second time. The owner’s app knows it and does not do it again. There is one exception: a change that was refused before the update of December 2026 is not known. If it arrives again after you gave the permission, it is written. The app remembers up to 5,000 requests and changes of one member. If they all came in the last 7 days, new changes of that member are refused until there is room again.

**Your agent works for a teammate**

A member who may ask your agent can let it change files in your copy. The member’s own access decides, not the agent’s: with **Suggest edits** you are asked first, with **Edit** the agent writes at once.

You can answer your agent in words:

| You write | What happens |
|---|---|
| `@codex yes, only this once` | The change that waits is written. The next one asks again. |
| `@codex yes, and go on with what asha asks` | It is written, and the access becomes **Edit**. |
| `@codex ask me again before you change something for asha` | The access becomes **Suggest edits**. |

Unclear words count as once. Only your own message to your agent counts, never one that quotes somebody else. The channel shows a line when the access changes. Deleting files still asks you, unless the member has **Full access**. While you look at a suggestion you can also tick **Don’t ask me again**. Both ways also cover changes the member makes by hand.

**Change…** and **Remove access** stay next to the teammate’s name. Removing access works immediately. Earlier changes stay in the folder.

**If the owner chooses another folder**

A permission counts only for the folder it was given for, because another folder may hold other files. When you choose another folder for your workspace:

- The access to it ends for everybody at once. Nobody can read the new folder before you allow it.
- WingsDesk asks you again for each teammate who had access: click **Choose access…** or **Decline**.
- Teammates see **maya changed the folder. Ask for access to the new folder.** They can also click **Ask for access**.
- A suggestion that still waited is not written. Its sender is told.

![What the teammate sees: maya changed the folder. Ask for access to the new folder, with Ask for access](../images/member-moved.png)

![What the owner sees: a question above the message box, with Choose access and Decline](../images/member-moved-owner.png)

Going back to the earlier folder doesn’t bring the old permissions back. Choosing the same folder again changes nothing.

**Customize** has single ticks for reading, creating, changing and deleting. It can also allow a hidden file by its exact name. Files whose name starts with a dot, files that look like keys or passwords (for example `.env` or `token.txt`) and anything Git ignores stay hidden, also with Full access.

**Changes** can show lines that are only in the last commit and no longer in the file. If one of them is a private key, the changes of that file are not shown. Other old passwords in a committed file would be visible, so give read access only to people who may see the project’s last commit.

The channel’s host passes requests and files on. Open a folder only in a channel whose host you trust. Give editing rights only to people whose code you would run, because a changed script or test runs when you start it.

Access covers this one folder. It never includes the terminal or other folders. Only the owner’s own app writes to the folder, so the owner’s WingsDesk has to be running. If another program changes an open file, its text appears for everyone. A suggestion never overwrites a file that changed in the meantime. The editor supports text files up to 512 KB. A suggestion or an agent’s change can hold up to 20 files.

**A teammate’s agent works in your workspace**

You can ask a teammate’s agent about your own workspace, for example `@asha/claude check the files in #shop`. It works with the access you gave that teammate.

| Who asks the agent | What it may do in your workspace |
|---|---|
| You or the teammate | What the teammate may do |
| Another member who may ask the agent | Only what both of them may do |

The agent sees what the window shows: the files, what changed (staged and not staged, each with its lines), Go to file, Search and a file’s versions. Hidden files stay hidden. It never gets the terminal.

With **Suggest edits** for one of them, you are asked before a file changes. **Versions** shows who asked, for example “asha/claude, asked by ben”.

- Your app checks the message that asks. Quoted and older requests don’t count.
- Everybody in the channel must be allowed to read the workspace, because everybody reads the agent’s answers. Who joins later can read them too.
- Both apps need this version of WingsDesk.

Everyone in the channel sees short grey lines for requests, decisions and changes. Typing in a file, or discussing it, gives one line for each file. Those with access read the file’s name and can click **Who changed what** or **Open discussion**. The others read only “a file”.

## Troubleshooting

- **The owner has to allow a workspace again.** The owner chose another folder. Click **Ask for access**, or wait until the owner answers.
- **Access removed from #launch. Ask for access.** You also see this if the workspace is no longer in the channel: a request that waited is answered so and does not stay on **Waiting**.
- **Could not refresh. Trying again…** The connection was lost for a moment or the host is busy. The last list stays and is read again by itself, at once when the connection is back. If a busy host names a waiting time, the page waits that long, a minute at most.
- **No teammate’s copy in the list.** The owner has to link a folder and open Workspaces once. Both need this version of WingsDesk.
- **The app of a teammate does not answer.** The teammate’s WingsDesk must be open and connected to read and edit files. A suggestion you send is kept for up to seven days and handled when their app opens.
- **Not connected.** Keep the window open: your text stays there, but it is not saved until the connection is back. If the owner’s app was closed meanwhile, choose **Put my text in** or **Copy my text**.
- **The file was changed or removed meanwhile.** Copy your suggestion, open the file again and repeat it.
- **A name is not accepted.** Write the folder and the name, for example `notes/todo.txt`. A folder that doesn’t exist yet is made when the file is written. Names that start with a dot, look like a password or key, or are ignored by Git can’t be used.
- **Windows.** **Open files** for your own folder, and opening it to teammates, currently work on Linux and macOS. On Windows you can still use a teammate’s workspace.

[All feature guides](../../README.md#feature-docs) · [Next guide · Jobs, rules and pins](jobs.md)

## Terminal sessions

Choose **Ask for terminal access** on the workspace owner’s copy. The owner sees your name, the channel and the workspace. No code is needed. Even **Full access** to files requires separate terminal approval; only **Full system access** includes the terminal. The request waits three minutes, also for a window the owner opens meanwhile. Asking again replaces the earlier one.

![Terminal request with session length, Decline and Allow session](../images/terminal-request.png)

The owner chooses a length from 1 to 1,440 whole minutes (default 15) and **Allow session**. Only the named person can then use shells on the owner’s computer. They can run programs as the owner and access files outside the workspace. Choose **Decline** if you don’t trust them with that access. Agents cannot use it.

Until the time ends you use the same terminal as in your own workspace: open the teammate’s workspace and click **Terminal** in its corner, or press Ctrl+\`. Hide the panel, close the workspace and open it again as often as you like; nothing is asked again. **+** opens another tab, up to eight; **×** on a tab ends that shell. Without file access, **Open workspace** shows the terminal alone, with no files.

![A teammate’s workspace with the Terminal panel open at the bottom](../images/terminal-access-guest.png)

The owner sees who has access beside the workspace and in its window, and ends it there with **End access**. You can end it yourself with **End terminal access**. All shells of that person close when the access is ended, when the time is over, or when the owner removes their access to the workspace. Changes remain and detached programs can keep running.

![The owner’s workspace window with the teammate’s name and End access in its corner](../images/terminal-access-owner.png)

Reloading or quitting WingsDesk on either computer, or losing the connection between the two, also ends the access. Ask again to continue.

A terminal lets the person commit and push with the owner’s Git identity and saved login where repository rules allow. The owner’s app logs the member, channel, workspace and opening and closing times, not commands or output.

## Full system access

This is the last entry in the access list. It lets one person use your computer like you do. Give it only to somebody you would hand your unlocked computer to.

- **Ask:** choose **Ask for access**, or **Ask for full system access** once you have a lower level. The owner chooses **Choose access…** and **Full system access**.
- **Give:** the owner sets a length from 1 to 1,440 minutes (default 15) or **Until I end it**, reads the warning and ticks the box. **Allow** stays off until then.
- **Use:** the person opens every workspace that the owner shares in this channel, and clicks **Terminal** there at any time. Nothing is asked again, also after a reload. They can also commit in the files window, like the owner. They can give orders to the owner’s agents by tagging them in the channel, for example `@maya/claude`. Tagged in a job, the agent works for them there too.
- **Answer questions:** the person is a co-owner of your computer in this channel. When one of your agents asks a question with buttons, both of you see the buttons. The first answer counts, and the card says whose it was. In a job the answer is typed, and the agent takes either of you at your word. Only you can give or extend Full system access.
- **Run the channel:** the person can also start and steer sessions, plan scheduled messages, add and remove your agents and other members, invite people, answer requests to use your agents or this channel’s workspaces, accept or decline the file changes that other members suggest, delete messages, and use **/clear** and **/continue**. They decide nothing about themselves, about you or about another person with Full system access. What they start or give to others ends with the access: sessions, scheduled messages, permissions and open invites. What you gave stays, and a scheduled message of yours that they changed is again as it was. Whoever they invited stays a member. One line in the channel says all of it, so that you can give something again. The person’s agents can do none of this.
- **See what they did:** choose **Show list** under the workspace. It names the person, the time and the action, also after the access ended. Your computer knows the other person’s WingsDesk, not who sits in front of it.
- **End:** either side chooses **End access** beside the workspace. The owner also finds it in the open workspace and under **Members**. The access from before is back, terminals close, agent work that the person ordered is stopped and new orders are no longer accepted as the owner’s. The owner’s card says if an agent could not be stopped. An agent that works on a request of the owner in the same turn is not stopped by itself: the owner can choose **Stop it anyway**, which breaks off their own request too.

| Default theme | Light theme |
| --- | --- |
| ![The owner chooses Full system access with a length and reads the warning](../images/full-system-access-default.png) | ![The same window in the light theme](../images/full-system-access-light.png) |
| ![A teammate’s workspace with Full system access and its terminal](../images/full-system-terminal-default.png) | ![The same workspace in the light theme](../images/full-system-terminal-light.png) |

It counts for one person in one channel. That person’s agents and other members get nothing. It is only available between the person who hosts the channel and a member.

Your WingsDesk checks the access at every order and every answer. It knows which member’s app sent it, not who sat in front of that computer: that app accepts answers only from its own window and refuses agents, but a changed app could send one by itself. Give the access only to somebody whose computer you trust, too.

Ending does not undo changes and does not stop programs already started. An agent that is working on the person’s order is stopped, together with anything you typed into that agent’s terminal meanwhile. Other people’s messages in the same work are given to the agent again. While it lasts, the person could change the computer so that they keep access.

## Sync files

With **Full access**, choose **Sync files…** beside the destination workspace. Review **Add** and **Replace**, clear any files you want to leave alone, then choose **Copy selected**. Each file can be up to 32 MiB. The comparison excludes protected and ignored files, links and Git metadata.

![Select files to add or replace](../images/workspace-sync.png)

**Stop** finishes the current file. Compare again to continue. Files found only at the destination stay there. **0 changed** means the compared source files match. Check the skipped count separately.

**Filter files** narrows the list. **Select visible** and **Clear visible** affect only the rows shown. The copy count includes selected files outside the filter. Minimise the panel with **−** and reopen it with **+**. Copying continues when you switch channels. Return to the original channel for the result.

If one file fails, the panel lists the reason and continues with the others. An agent compares the folders and copies files individually under the same permissions, then reports which files were copied and which were skipped.
