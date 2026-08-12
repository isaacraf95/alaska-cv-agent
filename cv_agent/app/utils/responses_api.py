import json
import time
import uuid

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

from cv_agent.app.utils import rate_limit, session_service, value_storage

# separate user_id namespace so API-originated sessions never collide with browser visitor sessions
RESPONSES_USER_ID = "open_responses_client"
_STREAM_CONFIG = RunConfig(streaming_mode=StreamingMode.SSE)


def extract_query_text(input_data) -> str:
    # `input` per the Open Responses spec is either a plain string, or a list of
    # message items — walk backwards for the last user-role item's text.
    if isinstance(input_data, str):
        return input_data
    if isinstance(input_data, list):
        for item in reversed(input_data):
            if not isinstance(item, dict):
                continue
            if item.get("role") not in ("user", None):
                continue
            content = item.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                texts = [
                    part.get("text", "") for part in content
                    if isinstance(part, dict) and part.get("type") in ("input_text", "text")
                ]
                if texts:
                    return "\n".join(t for t in texts if t)
    return ""


async def resolve_session(previous_response_id: str | None):
    svc = value_storage.get_shared_session_service()
    if previous_response_id:
        session_id = value_storage.get_session_for_response(previous_response_id)
        if session_id:
            session = await svc.get_session(
                app_name=session_service.APP_NAME, user_id=RESPONSES_USER_ID, session_id=session_id
            )
            if session is not None:
                return session
    return await svc.create_session(app_name=session_service.APP_NAME, user_id=RESPONSES_USER_ID)


async def inject_instructions(session, instructions: str):
    # per-request system instructions from the caller, attributed so they never masquerade as the user
    from google.adk.events import Event

    svc = value_storage.get_shared_session_service()
    event = Event(
        invocation_id="open_responses_instructions",
        author="caller_instructions",
        content=types.Content(role="user", parts=[types.Part(text=instructions)]),
        timestamp=time.time(),
    )
    await svc.append_event(session, event)


async def run_turn(session, query_text: str) -> tuple[str, dict]:
    """Runs one turn and returns (final_text, usage). Internal tool calls (kb_search,
    consult_publications, ...) are agent-internal and not surfaced as Responses API
    function_call items — a generic caller has no way to execute our private tools."""
    runner = value_storage.get_shared_runner()
    content = types.Content(role="user", parts=[types.Part(text=query_text)])
    text = ""
    usage = {"input_tokens": 0, "output_tokens": 0}

    async for event in runner.run_async(user_id=RESPONSES_USER_ID, session_id=session.id, new_message=content):
        if getattr(event, "usage_metadata", None):
            if event.usage_metadata.prompt_token_count:
                usage["input_tokens"] += event.usage_metadata.prompt_token_count
            if event.usage_metadata.candidates_token_count:
                usage["output_tokens"] += event.usage_metadata.candidates_token_count
        if not event.content or not event.content.parts:
            continue
        if event.is_final_response():
            for part in event.content.parts:
                if getattr(part, "text", None):
                    text += part.text

    rate_limit.record_usage(usage["input_tokens"], usage["output_tokens"])
    return text, usage


def record_response_session(response_id: str, session_id: str) -> None:
    value_storage.set_session_for_response(response_id, session_id)


def build_response_object(
    response_id: str, model: str, text: str, usage: dict, status: str = "completed", item_id: str | None = None
) -> dict:
    item_id = item_id or f"msg_{uuid.uuid4().hex}"
    return {
        "id": response_id,
        "object": "response",
        "created_at": int(time.time()),
        "status": status,
        "model": model,
        "output": [{
            "id": item_id,
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }],
        "usage": {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
        },
    }


def _sse(event_type: str, payload: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


async def stream_response_events(response_id: str, model: str, session, query_text: str):
    """Yields Open Responses-shaped SSE frames for one turn."""
    seq = 0

    def next_seq():
        nonlocal seq
        seq += 1
        return seq - 1

    created_at = int(time.time())
    item_id = f"msg_{uuid.uuid4().hex}"

    yield _sse("response.created", {
        "type": "response.created",
        "sequence_number": next_seq(),
        "response": {
            "id": response_id, "object": "response", "created_at": created_at,
            "status": "in_progress", "model": model, "output": [],
        },
    })
    yield _sse("response.output_item.added", {
        "type": "response.output_item.added",
        "sequence_number": next_seq(),
        "output_index": 0,
        "item": {"id": item_id, "type": "message", "role": "assistant", "status": "in_progress", "content": []},
    })
    yield _sse("response.content_part.added", {
        "type": "response.content_part.added",
        "sequence_number": next_seq(),
        "item_id": item_id, "output_index": 0, "content_index": 0,
        "part": {"type": "output_text", "text": "", "annotations": []},
    })

    text = ""
    usage = {"input_tokens": 0, "output_tokens": 0}
    sent_partial_text = False

    try:
        runner = value_storage.get_shared_runner()
        content = types.Content(role="user", parts=[types.Part(text=query_text)])
        async for event in runner.run_async(
            user_id=RESPONSES_USER_ID, session_id=session.id, new_message=content, run_config=_STREAM_CONFIG
        ):
            if getattr(event, "usage_metadata", None):
                if event.usage_metadata.prompt_token_count:
                    usage["input_tokens"] += event.usage_metadata.prompt_token_count
                if event.usage_metadata.candidates_token_count:
                    usage["output_tokens"] += event.usage_metadata.candidates_token_count
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if getattr(part, "function_call", None) or getattr(part, "function_response", None):
                    # internal tool calls stay internal for Open Responses callers — just marks
                    # the boundary before the next text run's own partial-vs-aggregated cycle
                    sent_partial_text = False
                    continue
                if not getattr(part, "text", None):
                    continue
                if event.partial:
                    sent_partial_text = True
                elif sent_partial_text:
                    continue  # already streamed via partials — this is the duplicate aggregated echo
                text += part.text
                yield _sse("response.output_text.delta", {
                    "type": "response.output_text.delta",
                    "sequence_number": next_seq(),
                    "item_id": item_id, "output_index": 0, "content_index": 0,
                    "delta": part.text,
                })
    except Exception as e:
        yield _sse("response.failed", {
            "type": "response.failed",
            "sequence_number": next_seq(),
            "response": {
                "id": response_id, "object": "response", "created_at": created_at,
                "status": "failed", "model": model,
                "error": {"message": str(e)},
            },
        })
        yield "data: [DONE]\n\n"
        return

    rate_limit.record_usage(usage["input_tokens"], usage["output_tokens"])

    yield _sse("response.output_text.done", {
        "type": "response.output_text.done",
        "sequence_number": next_seq(),
        "item_id": item_id, "output_index": 0, "content_index": 0,
        "text": text,
    })
    yield _sse("response.content_part.done", {
        "type": "response.content_part.done",
        "sequence_number": next_seq(),
        "item_id": item_id, "output_index": 0, "content_index": 0,
        "part": {"type": "output_text", "text": text, "annotations": []},
    })
    yield _sse("response.output_item.done", {
        "type": "response.output_item.done",
        "sequence_number": next_seq(),
        "output_index": 0,
        "item": {
            "id": item_id, "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        },
    })

    response_obj = build_response_object(response_id, model, text, usage, item_id=item_id)
    record_response_session(response_id, session.id)

    yield _sse("response.completed", {
        "type": "response.completed",
        "sequence_number": next_seq(),
        "response": response_obj,
    })
    yield "data: [DONE]\n\n"
