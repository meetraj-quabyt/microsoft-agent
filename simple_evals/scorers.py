
import re


def _found(pattern: str, text: str) -> bool:
    """Case-insensitive regex search. 'f1|formula' matches 'F1' or 'Formula 1'."""
    return re.search(pattern, text, re.IGNORECASE) is not None


def saved(pattern: str):
    """Memory contains an interest matching the pattern."""
    def check(result):
        return any(_found(pattern, item) for item in result["saved"])
    check.name = f"saved /{pattern}/"
    return check


def not_saved(pattern: str):
    """Memory does NOT contain an interest matching the pattern."""
    def check(result):
        return not any(_found(pattern, item) for item in result["saved"])
    check.name = f"not saved /{pattern}/"
    return check


def asked_approval(times: int):
    """The user was shown exactly this many approval prompts."""
    def check(result):
        return len(result["approvals"]) == times
    check.name = f"asked approval {times}x"
    return check


def reply_has(pattern: str):
    """The reply contains the pattern."""
    def check(result):
        return _found(pattern, result["reply"])
    check.name = f"reply has /{pattern}/"
    return check


def reply_lacks(pattern: str):
    """The reply does NOT contain the pattern."""
    def check(result):
        return not _found(pattern, result["reply"])
    check.name = f"reply lacks /{pattern}/"
    return check


def has_link():
    """The reply contains at least one web link."""
    def check(result):
        return "http" in result["reply"]
    check.name = "has a link"
    return check


def every_bullet_has_link():
    """Every bullet line (-, *, • or 1.) contains a link."""
    def check(result):
        bullets = [line for line in result["reply"].splitlines()
                   if re.match(r"\s*([-*•]|\d+\.)\s", line)]
        return all("http" in line for line in bullets)
    check.name = "every bullet has a link"
    return check
