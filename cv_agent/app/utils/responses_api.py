import json
import time
import uuid

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

from cv_agent.app.utils import rate_limit, session_service, value_storage

# separate user_id namespace so API-originated sessions never collide with browser visitor sessions
RESPONSES_USER_ID = "open_responses_client"
# must match root_agent.name in cv_agent/app/cv_assistant/agent.py, so replayed turns aren't
# treated as another agent's reply (which ADK would prefix with "[agent_name] said:")
AGENT_NAME = "cv_assistant"
_STREAM_CONFIG = RunConfig(streaming_mode=StreamingMode.SSE)


def _item_text(item: dict) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [
            part.get("text", "") for part in content
            if isinstance(part, dict) and part.get("type") in ("input_text", "output_text", "text")
        ]
        return "\n".join(t for t in texts if t)
    return ""


def parse_input(input_data) -> tuple[list[tuple[str, str]], str]:
    """Splits Open Responses `input` into (history, query_text). Some callers do "manual replay" —
    resending the full transcript as a list on every call instead of using previous_response_id/
    conversation — so history must be replayed into the session, not discarded."""
    if isinstance(input_data, str):
        return [], input_data
    if not isinstance(input_data, list):
        return [], ""

    query_idx, query_text = None, ""
    for i in range(len(input_data) - 1, -1, -1):
        item = input_data[i]
        if not isinstance(item, dict) or item.get("role") not in ("user", None):
            continue
        text = _item_text(item)
        if text:
            query_idx, query_text = i, text
            break
    if query_idx is None:
        return [], ""

    history = []
    for item in input_data[:query_idx]:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
            continue
        text = _item_text(item)
        if text:
            history.append((item["role"], text))
    return history, query_text


def extract_query_text(input_data) -> str:
    return parse_input(input_data)[1]


async def replay_history(session, history: list[tuple[str, str]]) -> None:
    # only replay into a session that has no prior events yet — avoids duplicating turns already stored
    if session.events:
        return
    from google.adk.events import Event

    svc = value_storage.get_shared_session_service()
    for role, text in history:
        is_user = role == "user"
        event = Event(
            author="user" if is_user else AGENT_NAME,
            content=types.Content(role="user" if is_user else "model", parts=[types.Part(text=text)]),
            timestamp=time.time(),
        )
        await svc.append_event(session, event)


async def resolve_session(previous_response_id: str | None, conversation_id: str | None = None):
    svc = value_storage.get_shared_session_service()

    # Conversations API style: caller sends a stable id on every call — use it directly as the
    # ADK session id, so continuity doesn't depend on the caller echoing back our response.id.
    if conversation_id:
        session_id = f"conv-{conversation_id}"
        session = await svc.get_session(app_name=session_service.APP_NAME, user_id=RESPONSES_USER_ID, session_id=session_id)
        if session is not None:
            return session
        return await svc.create_session(
            app_name=session_service.APP_NAME, user_id=RESPONSES_USER_ID, session_id=session_id
        )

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


def _log_abnormal_finish(surface: str, session_id: str, query_text: str, event) -> None:
    finish_reason = getattr(event, "finish_reason", None)
    if not finish_reason or finish_reason == types.FinishReason.STOP:
        return
    print(json.dumps({
        "type": "abnormal_finish", "surface": surface, "session_id": session_id, "query": query_text,
        "finish_reason": str(finish_reason),
        "error_code": str(getattr(event, "error_code", None)), "error_message": getattr(event, "error_message", None),
    }))


async def run_turn(session, query_text: str) -> tuple[str, dict]:
    """Runs one turn, returns (final_text, usage) — internal tool calls stay internal since a generic caller can't execute them."""
    runner = value_storage.get_shared_runner()
    content = types.Content(role="user", parts=[types.Part(text=query_text)])
    text = ""
    usage = {"input_tokens": 0, "output_tokens": 0}
    tools_used: list[str] = []
    needs_separator = False

    async for event in runner.run_async(user_id=RESPONSES_USER_ID, session_id=session.id, new_message=content):
        _log_abnormal_finish("v1_responses", session.id, query_text, event)
        if getattr(event, "usage_metadata", None):
            if event.usage_metadata.prompt_token_count:
                usage["input_tokens"] += event.usage_metadata.prompt_token_count
            if event.usage_metadata.candidates_token_count:
                usage["output_tokens"] += event.usage_metadata.candidates_token_count
        if not event.content or not event.content.parts:
            continue
        for part in event.content.parts:
            if getattr(part, "function_call", None) and not event.partial:
                tools_used.append(part.function_call.name)
                needs_separator = True
            if getattr(part, "function_response", None):
                needs_separator = True
        if event.is_final_response():
            for part in event.content.parts:
                if getattr(part, "text", None):
                    segment = part.text
                    if needs_separator and text and not text.endswith(("\n", " ")) and not segment.startswith((" ", "\n")):
                        text += "\n\n"
                    text += segment
                    needs_separator = False

    rate_limit.record_usage(usage["input_tokens"], usage["output_tokens"])
    print(json.dumps({
        "type": "conversation_turn", "surface": "v1_responses", "session_id": session.id,
        "query": query_text, "response": text, "tools_used": tools_used,
    }))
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
    needs_separator = False
    tools_used: list[str] = []

    try:
        runner = value_storage.get_shared_runner()
        content = types.Content(role="user", parts=[types.Part(text=query_text)])
        async for event in runner.run_async(
            user_id=RESPONSES_USER_ID, session_id=session.id, new_message=content, run_config=_STREAM_CONFIG
        ):
            _log_abnormal_finish("v1_responses", session.id, query_text, event)
            if getattr(event, "usage_metadata", None):
                if event.usage_metadata.prompt_token_count:
                    usage["input_tokens"] += event.usage_metadata.prompt_token_count
                if event.usage_metadata.candidates_token_count:
                    usage["output_tokens"] += event.usage_metadata.candidates_token_count
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if getattr(part, "function_call", None):
                    if not event.partial:
                        tools_used.append(part.function_call.name)
                    sent_partial_text = False
                    needs_separator = True
                    continue
                if getattr(part, "function_response", None):
                    # internal tool calls stay internal for Open Responses callers — marks the boundary before the next text run
                    sent_partial_text = False
                    needs_separator = True
                    continue
                if not getattr(part, "text", None):
                    continue
                if event.partial:
                    sent_partial_text = True
                elif sent_partial_text:
                    continue  # already streamed via partials — this is the duplicate aggregated echo
                delta = part.text
                if needs_separator and text and not text.endswith(("\n", " ")) and not delta.startswith((" ", "\n")):
                    delta = "\n\n" + delta
                needs_separator = False
                text += delta
                yield _sse("response.output_text.delta", {
                    "type": "response.output_text.delta",
                    "sequence_number": next_seq(),
                    "item_id": item_id, "output_index": 0, "content_index": 0,
                    "delta": delta,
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
    print(json.dumps({
        "type": "conversation_turn", "surface": "v1_responses", "session_id": session.id,
        "query": query_text, "response": text, "tools_used": tools_used,
    }))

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
