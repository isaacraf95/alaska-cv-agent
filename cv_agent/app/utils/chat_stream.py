import json
from typing import AsyncGenerator

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

from cv_agent.app.utils import rate_limit, value_storage

_STREAM_CONFIG = RunConfig(streaming_mode=StreamingMode.SSE)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _log_abnormal_finish(session_id: str, query_text: str, event) -> None:
    finish_reason = getattr(event, "finish_reason", None)
    if not finish_reason or finish_reason == types.FinishReason.STOP:
        return
    print(json.dumps({
        "type": "abnormal_finish", "surface": "chat", "session_id": session_id, "query": query_text,
        "finish_reason": str(finish_reason),
        "error_code": str(getattr(event, "error_code", None)), "error_message": getattr(event, "error_message", None),
    }))


async def stream_chat_events(session, query_text: str) -> AsyncGenerator[str, None]:
    """SSE events for assistant-ui: text/function_call/function_response/done/error — sends partial deltas and drops the final aggregated echo unless no partial ever arrived."""
    runner = value_storage.get_shared_runner()
    content = types.Content(role="user", parts=[types.Part(text=query_text)])
    input_tokens = 0
    output_tokens = 0
    sent_partial_text = False
    needs_separator = False
    response_text = ""
    tools_used: list[str] = []

    try:
        async for event in runner.run_async(
            user_id=session.user_id, session_id=session.id, new_message=content, run_config=_STREAM_CONFIG
        ):
            _log_abnormal_finish(session.id, query_text, event)
            if getattr(event, "usage_metadata", None):
                if event.usage_metadata.prompt_token_count:
                    input_tokens += event.usage_metadata.prompt_token_count
                if event.usage_metadata.candidates_token_count:
                    output_tokens += event.usage_metadata.candidates_token_count
            if not event.content or not event.content.parts:
                continue
            for part in event.content.parts:
                if getattr(part, "function_call", None):
                    if event.partial:
                        continue  # incremental function-call-argument chunk, not for display
                    fc = part.function_call
                    tools_used.append(fc.name)
                    yield _sse({
                        "type": "function_call",
                        "id": fc.id or fc.name,
                        "name": fc.name,
                        "args": dict(fc.args or {}),
                    })
                elif getattr(part, "function_response", None):
                    fr = part.function_response
                    yield _sse({
                        "type": "function_response",
                        "id": fr.id or fr.name,
                        "name": fr.name,
                        "result": fr.response,
                    })
                    # a tool call/response marks the boundary before the next text run's own partial-vs-aggregated cycle
                    sent_partial_text = False
                    needs_separator = True
                elif getattr(part, "text", None):
                    if event.partial:
                        sent_partial_text = True
                        if needs_separator and response_text and not response_text.endswith(("\n", " ")) and not part.text.startswith((" ", "\n")):
                            response_text += "\n\n"
                        needs_separator = False
                        response_text += part.text
                        yield _sse({"type": "text", "content": part.text})
                    elif not sent_partial_text:
                        if needs_separator and response_text and not response_text.endswith(("\n", " ")) and not part.text.startswith((" ", "\n")):
                            response_text += "\n\n"
                        needs_separator = False
                        response_text += part.text
                        yield _sse({"type": "text", "content": part.text})
    except Exception as e:
        yield _sse({"type": "error", "message": str(e)})

    rate_limit.record_usage(input_tokens, output_tokens)
    print(json.dumps({
        "type": "conversation_turn", "surface": "chat", "session_id": session.id,
        "query": query_text, "response": response_text, "tools_used": tools_used,
    }))
    yield _sse({"type": "done"})
