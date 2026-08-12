import hashlib
import os
import time

_VISITOR_WINDOW_SECONDS = 600  # 10 minutes
_VISITOR_MAX_MESSAGES = int(os.getenv("CV_AGENT_VISITOR_RATE_LIMIT", "15"))
_DAILY_TOKEN_BUDGET = int(os.getenv("CV_AGENT_DAILY_TOKEN_BUDGET", "1000000"))
_CONTACT_WINDOW_SECONDS = 86400  # 24 hours
_CONTACT_MAX_PER_SESSION = int(os.getenv("CV_AGENT_CONTACT_LIMIT", "3"))

# in-memory, per-instance — fine for a low-traffic prototype on a single Cloud
# Run instance; a scale-out to multiple instances would give each its own counters
_visitor_timestamps: dict[str, list[float]] = {}
_daily_usage: dict[str, int] = {}
_contact_history: dict[str, list[tuple[float, str]]] = {}


def check_visitor_rate(visitor_id: str) -> str | None:
    """Returns an error message if this visitor is over the rate limit, else None."""
    if _VISITOR_MAX_MESSAGES <= 0:
        return None
    now = time.time()
    window_start = now - _VISITOR_WINDOW_SECONDS
    timestamps = [t for t in _visitor_timestamps.get(visitor_id, []) if t > window_start]
    if len(timestamps) >= _VISITOR_MAX_MESSAGES:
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


def check_contact_rate(session_id: str, message: str) -> str | None:
    """Guards the contact-relay tool specifically. Keyed by ADK session id, which
    is unique per conversation on both /chat (one session per browser visitor)
    and /v1/responses (one session per previous_response_id chain) — unlike
    tool_context.user_id, which on /v1/responses is a single constant shared by
    every caller of that API surface. Returns "duplicate" if this conversation
    already sent this same message recently (so a retry/resend doesn't email
    Isaac twice), "rate_limited" if it's over the per-conversation cap, or None
    if it's fine to send.
    """
    now = time.time()
    window_start = now - _CONTACT_WINDOW_SECONDS
    history = [(t, h) for t, h in _contact_history.get(session_id, []) if t > window_start]

    msg_hash = hashlib.sha256(message.strip().lower().encode()).hexdigest()
    if any(h == msg_hash for _, h in history):
        _contact_history[session_id] = history
        return "duplicate"
    if len(history) >= _CONTACT_MAX_PER_SESSION:
        _contact_history[session_id] = history
        return "rate_limited"

    history.append((now, msg_hash))
    _contact_history[session_id] = history
    return None
