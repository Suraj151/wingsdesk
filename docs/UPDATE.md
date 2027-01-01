# Update and uninstall

Back to the [README](../README.md).

## Update

WingsDesk checks at startup and hourly. If a check was missed during sleep, returning to the window checks again. Dismissing the notice hides it for that version.

The notice appears in a strip at the bottom of the window when a newer version is there. Choose one of two ways. Both do the same steps.

| | Ubuntu or macOS | Windows |
|---|---|---|
| **In the window** | **How to update → Update now** (also under **Help → Check for updates…**) | The same. It continues in a console window |
| **In a terminal** | `wingsdesk update` | Double-click `windows/Update Desktop.bat` in a download of WingsDesk |

![The window Software update with the button Update now](images/update-now.png)

What happens, and what you do:

1. **It checks.** If you already have the newest version, it says so and stops.
2. **It asks.** You see which agents are working or idle, whether WingsDesk is open and whether teammates get disconnected. Running agents use the files that an update replaces, so they have to be stopped first. Choose **Cancel**, or press Enter in the terminal, and nothing changes: let the agents finish and update later.
3. **It downloads and checks the new version**, while everything still runs. If an agent starts or gets new work meanwhile, it asks again.
4. **It stops the agents and closes WingsDesk.** If a file in the window isn't saved, WingsDesk asks you there.
5. **It installs and opens WingsDesk again**, usually within a few minutes. Your chats, settings and uploads stay.
6. **You start your agents again** under **WingsDesk → Start agent**. The update names the ones it stopped. **Choose session…** continues their earlier conversation.

If something goes wrong, the version you had is put back and the message says what to do next. Using team channels? Update both computers.

**Your version has no Update now button yet?** Then its update doesn't ask about agents either. This one time, stop your agents, choose **WingsDesk → Quit WingsDesk…** and run `wingsdesk update`.

For a script: `wingsdesk update --yes` agrees to every question in advance. Without a terminal and without `--yes`, nothing is changed.

You can also update from a new download or a Git clone, from any folder: run the installer in it, as in [Install](../README.md#2-install). It asks the same questions, and one more if it can't tell that the download is newer than your version. In a Git clone, `sh macos-linux/update.sh` pulls the changes first.


## Uninstall

1. Stop the agents and choose **WingsDesk → Quit WingsDesk…**.
2. Ubuntu or macOS: run `wingsdesk uninstall`. Windows: double-click `windows/Uninstall Desktop.bat` in a download of WingsDesk.
3. Choose what happens to your data:
   - Type `uninstall` to remove the program and **keep** your settings, chats, uploads and backups. If you install WingsDesk again, they are back.
   - Type `delete` to erase those too. You confirm this with the full name of the folder. **It can't be undone.**
   - Press Enter to cancel.

Your projects, Claude Code and other agents stay. The folder `.local/state/wingsdesk` in your home folder keeps window settings and the keys of team channels. If you erased your data, you can delete it too.
