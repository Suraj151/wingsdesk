"""Model changes for a locally confirmed session, independent of launch settings."""
import re


def claude_family(model):
    """Recognize a reported Claude model ID, including the extended context suffix."""
    if not isinstance(model, str) or len(model) > 80:
        return None
    match = re.fullmatch(r"claude-(opus|sonnet|haiku|fable)(?:-[0-9]+)*(?:\[1m\])?", model)
    return match[1] if match else None


def command(provider, model):
    if (provider == "claude" and isinstance(model, str) and model != "default"
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", model)):
        return "/model " + model
    return None


def plan(agent, model, requester):
    if not requester or requester != agent.get("owner"):
        return "refuse", "Only the owner can change this session."
    return readiness(agent, model)


def matches(requested, reported, models):
    """Only resolve a family alias when the provider lists a single matching ID."""
    if requested == reported:
        return True
    if not requested or requested not in models or requested.startswith("claude-"):
        return False
    ids = [m for m in models if m.startswith("claude-" + requested + "-")]
    # A family alias can resolve to a newer release than the bundled list.
    return len(ids) == 1 and claude_family(reported) == requested


def readiness(agent, model):
    """Evaluate after owner authorization, including after any wait."""
    if model not in (agent.get("models") or ()) or not command(agent.get("provider"), model):
        return "refuse", "Choose a supported session model."
    if matches(model, agent.get("model"), agent["models"]):
        return "refuse", "Already using that model."
    state = agent.get("state")
    if state == "limited" and agent.get("model_limited") and not agent.get("prompt_open"):
        state = "idle"
    if state not in ("idle", "working", "active", "thinking", "tool", "busy", "approval",
                     "waiting", "question", "signin", "model_choice", "account_choice"):
        return "refuse", "Session unavailable."
    if state != "idle" or any(agent.get(k) for k in ("approval", "asks", "model_choice", "account_choice")):
        return "queue", "Waiting for the agent to finish."
    return "send", ""
