import json
from typing import AsyncGenerator

from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

from cv_agent.app.utils import rate_limit, value_storage

_STREAM_CONFIG = RunConfig(streaming_mode=StreamingMode.SSE)


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


async def stream_chat_events(session, query_text: str) -> AsyncGenerator[str, None]:
    """SSE events for the assistant-ui frontend: function_call, function_response, text, done, error.

    Runs with StreamingMode.SSE so text arrives as real token deltas (typewriter
    effect) instead of one block at the end. ADK emits both partial chunks
    (event.partial=True) and a final aggregated event per turn; forwarding both
    would duplicate the text, so partials are what get sent and the aggregated
    text event is dropped — unless no partial ever arrived (e.g. a very short
    reply may skip straight to the aggregated event), in which case that's our
    only chance to send it.
    """
    runner = value_storage.get_shared_runner()
    content = types.Content(role="user", parts=[types.Part(text=query_text)])
    input_tokens = 0
    output_tokens = 0
    sent_partial_text = False

    try:
        async for event in runner.run_async(
            user_id=session.user_id, session_id=session.id, new_message=content, run_config=_STREAM_CONFIG
        ):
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
                    # a tool call/response marks the boundary before the next text run,
                    # which gets its own partial-vs-aggregated cycle
                    sent_partial_text = False
                elif getattr(part, "text", None):
                    if event.partial:
                        sent_partial_text = True
                        yield _sse({"type": "text", "content": part.text})
                    elif not sent_partial_text:
                        yield _sse({"type": "text", "content": part.text})
    except Exception as e:
        yield _sse({"type": "error", "message": str(e)})

    rate_limit.record_usage(input_tokens, output_tokens)
    yield _sse({"type": "done"})
