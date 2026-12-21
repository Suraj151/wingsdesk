"""Starts wingsdesk.approvals.owner_panel. This path is used by installed shortcuts, hooks and scripts, so keep it."""
import runpy

if __name__ == "__main__":
    runpy.run_module("wingsdesk.approvals.owner_panel", run_name="__main__", alter_sys=False)
