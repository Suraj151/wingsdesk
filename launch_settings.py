"""Starts wingsdesk.agents.launch_settings. This path is used by installed shortcuts, hooks and scripts, so keep it."""
import runpy

if __name__ == "__main__":
    runpy.run_module("wingsdesk.agents.launch_settings", run_name="__main__", alter_sys=False)

else:
    # Installed launchers import read() to select the saved permission preset.
    from wingsdesk.agents.launch_settings import read
