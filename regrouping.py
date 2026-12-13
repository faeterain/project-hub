def eligible(sessions: list[dict], choices: dict, start: str = "", end: str = "") -> list[dict]:
    """Return sessions eligible for agent regrouping using CLI UTC date bounds."""
    out: list[dict] = []
    for s in sessions:
        if s.get("sub") or s.get("id") in choices:
            continue
        day = (s.get("end") or "")[:10]
        if start and day < start:
            continue
        if end and day > end:
            continue
        out.append(s)
    return out


def preview(sessions: list[dict], choices: dict, start: str = "", end: str = "") -> dict:
    """Summarize eligible sessions and token estimates without reading prompt logs."""
    items = eligible(sessions, choices, start, end)
    return {
        "count": len(items),
        "brief_tokens": sum(s.get("brief_tokens") or 0 for s in items),
        "full_tokens": sum(s.get("full_tokens") or 0 for s in items),
        "unknown_count": sum(1 for s in items if not (s.get("brief_tokens") or 0) or not (s.get("full_tokens") or 0)),
    }
