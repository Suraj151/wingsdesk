# Large projects

A workspace can be as big as your project: lakhs of files, many Git submodules, `node_modules` or build folders. WingsDesk never reads the whole folder at once, so a big project opens as quickly as a small one.

## How to use it

1. Create a [workspace](workspaces.md) for the project’s top folder, as for any other project.
2. Click the workspace’s name in the left panel. [The files window](workspace-access.md#the-files-window) lists the top folder straight away.
3. Click a folder to unfold it. Only then is that folder read. Folders you never open cost nothing.
4. Press **Ctrl+P** to find a file by name, also in folders you never opened. Press **Ctrl+Shift+F** to search in the files’ text.
5. Click a submodule to work in it. **Changes** and the Git status then come from that submodule.

## Submodules

- **The icon.** A submodule, or a repository of its own inside the workspace, has its own folder icon. Point at it to read its name.
- **Git follows where you are.** A file inside a submodule shows its changes against that submodule’s last commit, not the parent’s. Outside every submodule, the parent repository answers.
- **Changed files.** The list under the file tree follows you too. In a submodule its title is **Changes in** and the submodule’s name, and it lists the files changed there, under **Staged** and **Unstaged**. A file with both is in both groups. **All** goes back to the whole workspace.
- **In the parent.** A changed submodule is one line in the parent’s changed files. Click that line to see the files changed inside it.
- **Very many changes.** The list shows the first 5,000 changed files. The folders in the tree mark every change, so you can find the others there.

## Search

Use **Find a file by name** (Ctrl+P) for names and paths. Select the magnifying glass beside the workspace name (Ctrl+Shift+F) to search inside files. Choose **× Close search** or press **Escape** in the search field to return to the file list. Both searches run in the background. In a very big project they look for a few seconds and show what they found first. Type more letters, or a part of the path such as `payments/cart`, for the rest.

The Search box works like VS Code. **Aa** matches upper and lower case exactly, **ab** finds whole words only, and **.\*** searches with a regular expression. Alt+C, Alt+W and Alt+R turn them on and off while you type. If the regular expression is wrong, you see what is wrong instead of results. Click **…** under the box, at its right end, to choose **files to include** and **files to exclude**, separated by commas, for example `src/**, *.c` or `build/**`. Opening the filters puts the cursor in **files to include**. Press **Tab** to move the highlighted border to **files to exclude**. A name without `/` matches anywhere, and **files to exclude** wins. The words, **Aa**, **ab**, **.\***, the files to include or exclude and whether search was open stay with the workspace: go to another channel or reload, open the workspace again, and the search is as you left it, as in VS Code. If google-re2 is not installed, **.\*** is greyed out.

![Search in all files: one box with Aa, ab and .*, and … under it for the files to include or exclude](../images/workspace-search.png)

Files that Git ignores, Git’s own folders, links and hidden files are never searched or listed, even if you include them.

The folder can be a Git project, a plain folder with several projects in it, or an unpacked project without Git. Each project’s own `.gitignore` files count in all of them.

## Tips

- Link the folder you really work in. A workspace for a whole disk works, but every search then has more to read.
- Let Git ignore build output and downloaded packages (`.gitignore`). WingsDesk then skips them too.
- The first unfold of a folder with many thousands of entries takes longer; it comes in parts and the list says when there is more.
- The **M**, **A** and **D** marks can come a little after the files in a very large repository. Click **Refresh** if you need them at once.
- Ask an agent about one folder or submodule, for example `@claude explain #shop/payments`, rather than the whole project.

## Troubleshooting

- **A folder shows no marks.** Git is still working. The marks come with the next refresh.
- **A file isn’t found by Ctrl+P.** Check that Git doesn’t ignore it and that its name doesn’t start with a dot.
- **Search shows only some results.** Type more of the words or a part of the path. Results come from the folders found first.

[All feature guides](../../README.md#detailed-feature-docs) · [Next guide · Change reviews and sharing](reviews.md)
