import json
import time

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext


def before_agent_callback(callback_context: CallbackContext) -> None:
    # refreshed every turn so the model's {current_date} is never stale
    callback_context.state["current_date"] = time.strftime("%Y-%m-%d", time.gmtime())
    return None


# --- Context safety net ------------------------------------------------------
# ADK replays the full event history into the model every turn, so an
# unusually long session (many back-and-forth turns) grows without bound. Our
# tool payloads are small (a few KB of markdown per kb_search/consult_publications
# call, nothing like a full file write), so this is a slow-growing risk rather
# than the acute one the QA agent's compaction solves — but it's not zero, so
# a cheap hard-ceiling net is worth having. Deliberately NOT ported from that
# agent: the recency-budget tiering (nothing here is big enough to need it),
# call-arg elision (we have no write tools with bulky args), and the text
# sliding-window (skipped on purpose — an earlier version of that exact
# mechanism replaced old text with a placeholder and the model echoed the
# placeholder back as its own answer; simplest fix is to never rewrite text at
# all, which this doesn't).
_HARD_BUDGET_TOKENS = 120_000
_MIN_RESPONSE_STUB_CHARS = 800


def _chars(obj) -> int:
    try:
        return len(json.dumps(obj, default=str))
    except Exception:
        return len(str(obj))


def _estimate_tokens(contents) -> int:
    total = 0
    for c in contents:
        for p in (c.parts or []):
            if getattr(p, "text", None):
                total += len(p.text)
            fr = getattr(p, "function_response", None)
            if fr is not None and fr.response is not None:
                total += _chars(fr.response)
    return total // 4


def _collapse_response(resp) -> dict:
    keep = {"status": resp.get("status")} if isinstance(resp, dict) and "status" in resp else {}
    keep["note"] = "Payload omitted to conserve context. Call this tool again if you need the full data."
    return keep


def before_model_callback(callback_context: CallbackContext, llm_request: LlmRequest) -> None:
    contents = llm_request.contents or []
    if _estimate_tokens(contents) <= _HARD_BUDGET_TOKENS:
        return None

    # current turn = from the last user *text* message onward; never touched
    current_turn_start = 0
    for i, content in enumerate(contents):
        if content.role == "user" and any(getattr(p, "text", None) for p in (content.parts or [])):
            current_turn_start = i

    collapsed = 0
    for i in range(current_turn_start):
        for part in (contents[i].parts or []):
            fr = getattr(part, "function_response", None)
            if fr is not None and fr.response is not None and _chars(fr.response) >= _MIN_RESPONSE_STUB_CHARS:
                fr.response = _collapse_response(fr.response)
                collapsed += 1
        if _estimate_tokens(contents) <= _HARD_BUDGET_TOKENS:
            break

    if collapsed:
        print(json.dumps({
            "type": "before_model_callback",
            "message": "Collapsed old tool responses to stay under the context budget",
            "collapsed_responses": collapsed,
            "final_input_tokens_est": _estimate_tokens(contents),
        }))

    return None


def on_tool_error_callback(tool: BaseTool, args: dict, tool_context: ToolContext, error: Exception) -> dict:
    # converts an uncaught tool exception into a structured response instead of aborting the stream.
    # full detail (tool name, raw exception) goes only to the server log — the returned message is
    # what the model sees and what /chat forwards verbatim to the frontend, so it stays generic.
    print(json.dumps({
        "type": "on_tool_error_callback",
        "tool_name": tool.name,
        "tool_args": args,
        "message": str(error),
    }))
    return {"status": "error", "message": "That tool is not available right now. Do not retry it."}
