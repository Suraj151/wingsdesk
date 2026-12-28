"""Exercise the real job evidence and review steps with two test identities."""
import json
from urllib.request import Request, urlopen


def context(agent, channel, job):
    path = f"/api/rules/active?channel={channel}&job_id={job}"
    with urlopen(Request(agent.room.base + path, headers={"Authorization": "Bearer " + agent.token}), timeout=10) as r:
        return json.load(r)


def verify_job(worker, reviewer, job, words, channel="general"):
    """Take down the expected request, show that a self-report is insufficient and check it independently."""
    dest = dict(channel=channel, job_id=job)
    pending = context(worker, channel, job)["pending_tasks"]
    row, = [p for p in pending if p["agent"] == worker.name and words in p["words"]]
    request = dict(**dest, message_id=row["request"])
    added = worker.tool("chat_expect", action="add", points=[
        dict(words=words, when="checking this job", scope="task", kind="do")], **request)
    assert "Taken down" in added, added
    point = int(added.split("[", 1)[1].split("]", 1)[0])
    said = worker.tool("chat_expect", action="report", id=point, state="delivered",
                       proof=f"Checked the job request: {words}", **request)
    assert "Reported" in said, said
    refused = worker.tool("chat_send", message="[done] Before review", **dest)
    assert "independent review" in refused, refused
    context(reviewer, channel, job)
    actual = reviewer.tool("chat_read", since_id=-1, **dest)
    assert words in actual, actual
    checked = reviewer.tool("chat_expect", action="check", id=point, ok=True,
                            proof="Compared the point with the original job message.", **request)
    assert "Checked:" in checked, checked
