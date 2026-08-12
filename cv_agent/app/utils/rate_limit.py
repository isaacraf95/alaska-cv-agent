import hashlib
import os
import time

_VISITOR_WINDOW_SECONDS = 600  # 10 minutes
_VISITOR_MAX_MESSAGES = int(os.getenv("CV_AGENT_VISITOR_RATE_LIMIT", "15"))
_DAILY_TOKEN_BUDGET = int(os.getenv("CV_AGENT_DAILY_TOKEN_BUDGET", "1000000"))
_CONTACT_WINDOW_SECONDS = 86400  # 24 hours
_CONTACT_MAX_PER_SESSION = int(os.getenv("CV_AGENT_CONTACT_LIMIT", "3"))

# in-memory, per-instance — fine for a single Cloud Run instance; scaling out would give each its own counters
_visitor_timestamps: dict[str, list[float]] = {}
_daily_usage: dict[str, int] = {}
_contact_history: dict[str, list[tuple[float, str]]] = {}


def _sweep(store: dict[str, list], window_seconds: float, now: float, time_of=lambda e: e) -> None:
    # opportunistic full-dict cleanup so inactive visitors/sessions don't accumulate forever
    window_start = now - window_seconds
    for key in [k for k, entries in store.items() if not any(time_of(e) > window_start for e in entries)]:
        del store[key]


def check_visitor_rate(visitor_id: str) -> str | None:
    """Returns an error message if this visitor is over the rate limit, else None."""
    if _VISITOR_MAX_MESSAGES <= 0:
        return None
    now = time.time()
    _sweep(_visitor_timestamps, _VISITOR_WINDOW_SECONDS, now)
    window_start = now - _VISITOR_WINDOW_SECONDS
    timestamps = [t for t in _visitor_timestamps.get(visitor_id, []) if t > window_start]
    if len(timestamps) >= _VISITOR_MAX_MESSAGES:
        _visitor_timestamps[visitor_id] = timestamps
        return "You're sending messages too quickly. Please wait a few minutes and try again."
    timestamps.append(now)
    _visitor_timestamps[visitor_id] = timestamps
    return None


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def check_global_budget() -> str | None:
    """Returns an error message if today's token budget is exhausted, else None."""
    if _DAILY_TOKEN_BUDGET <= 0:
        return None
    if _daily_usage.get(_today(), 0) >= _DAILY_TOKEN_BUDGET:
        return "The assistant has reached its usage limit for today. Please try again tomorrow."
    return None


def record_usage(input_tokens: int, output_tokens: int) -> None:
    today = _today()
    _daily_usage[today] = _daily_usage.get(today, 0) + input_tokens + output_tokens


def _hash_message(message: str) -> str:
    return hashlib.sha256(message.strip().lower().encode()).hexdigest()


def check_contact_rate(session_id: str, message: str) -> str | None:
    """Read-only check for the contact-relay tool, keyed by session id — does not record; call record_contact_sent once delivery actually succeeds."""
    now = time.time()
    _sweep(_contact_history, _CONTACT_WINDOW_SECONDS, now, time_of=lambda e: e[0])
    window_start = now - _CONTACT_WINDOW_SECONDS
    history = [(t, h) for t, h in _contact_history.get(session_id, []) if t > window_start]

    if any(h == _hash_message(message) for _, h in history):
        return "duplicate"
    if len(history) >= _CONTACT_MAX_PER_SESSION:
        return "rate_limited"
    return None


def record_contact_sent(session_id: str, message: str) -> None:
    # only call this once the message was actually delivered (or logged) — a failed attempt must stay retryable
    now = time.time()
    window_start = now - _CONTACT_WINDOW_SECONDS
    history = [(t, h) for t, h in _contact_history.get(session_id, []) if t > window_start]
    history.append((now, _hash_message(message)))
    _contact_history[session_id] = history
