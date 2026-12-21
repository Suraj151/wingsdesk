"""Local-only Git fixture shared by the browser and workspace gate checks."""
import subprocess


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=test",
                           "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false",
                           "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=always",
                           *args], check=True, capture_output=True, text=True).stdout


def nested(base):
    root, outer, inner = (base / name for name in ("shop", "library", "sensor"))
    for folder in (inner, outer, root):
        folder.mkdir()
        git(folder, "init", "-q")
        (folder / "same.txt").write_text("base\n")
        if folder == outer:
            git(folder, "submodule", "add", "-q", str(inner), "vendor/sensor")
            (folder / "src").mkdir()
            for name in ("old name.txt", "delete.txt", "remove.txt", "src/code.py"):
                (folder / name).write_text(name + "\n")
            (folder / ".gitignore").write_text("ignored.txt\n")
        if folder == root:
            git(folder, "submodule", "add", "-q", str(outer), "apps/firmware")
        git(folder, "add", ".")
        git(folder, "commit", "-qm", "base")
    git(root, "submodule", "update", "--init", "--recursive")
    fw = root / "apps/firmware"
    (root / "same.txt").write_text("root change\n")
    (fw / "same.txt").write_text("stage\n")
    git(fw, "add", "same.txt")
    (fw / "same.txt").write_text("working copy\n")
    git(fw, "mv", "old name.txt", "new name.txt")
    git(fw, "rm", "-q", "remove.txt")
    (fw / "delete.txt").unlink()
    for name in ("fresh.txt", ".env", "ignored.txt", "vendor/sensor/same.txt"):
        (fw / name).write_text("changed\n")
    return root
