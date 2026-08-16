import os
import time
import uuid

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from cv_agent.app.utils import chat_stream, rate_limit, responses_api, session_service

app = FastAPI(title="CV Agent")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup():
    session_service.build()


@app.get("/")
def health():
    return {"status": "ok"}


@app.get("/.well-known/agent-card.json")
def agent_card():
    base_url = os.getenv("CV_AGENT_BASE_URL", "https://cv-agent-backend-392808946062.us-central1.run.app")
    frontend_url = os.getenv("CV_AGENT_FRONTEND_URL", "https://cv-agent-frontend-392808946062.us-central1.run.app")
    interface_url = f"{base_url}/v1"
    return JSONResponse({
        # v1.0 shape (supportedInterfaces) plus legacy v0.3 fields alongside it — harmless for v1.0, required for v0.3
        "protocolVersion": "1.0",
        "name": "Alaska - Asistente de CV de Isaac Aguilar",
        "description": (
            "Responde preguntas sobre la trayectoria profesional de Isaac Aguilar Figueroa: "
            "experiencia laboral, habilidades, proyectos, publicaciones y su tesis de maestría. "
            "Basado en su CV y publicaciones; declina solicitudes fuera de ese alcance."
        ),
        "version": "1.0.0",
        "url": interface_url,
        "preferredTransport": "HTTP+JSON",
        "supportedInterfaces": [
            {
                "url": interface_url,
                "protocolBinding": "HTTP+JSON",
                "protocolVersion": "1.0",
            },
        ],
        "iconUrl": f"{frontend_url}/alaska.png",
        "provider": {
            "name": "Isaac Aguilar Figueroa",
            "url": frontend_url,
        },
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "extendedAgentCard": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "securitySchemes": {
            "bearerAuth": {
                "type": "http",
                "scheme": "bearer",
                "description": "Se requiere un bearer token para POST /v1/responses.",
            },
        },
        "security": [{"bearerAuth": []}],
        "skills": [
            {
                "id": "cv-qa",
                "name": "Preguntas sobre el CV",
                "description": (
                    "Responde preguntas sobre la experiencia laboral, habilidades, proyectos "
                    "y publicaciones de Isaac, basado en su CV y su corpus de publicaciones."
                ),
                "tags": ["cv", "reclutamiento", "perfil-profesional"],
                "examples": [
                    "¿Cuál es la experiencia de Isaac con agentes de IA?",
                    "¿En qué empresa trabaja Isaac actualmente?",
                    "Cuéntame sobre la tesis de Isaac",
                    "¿Qué tecnologías domina Isaac?",
                ],
            },
            {
                "id": "contact-relay",
                "name": "Relevo de contacto",
                "description": "Transmite un mensaje del visitante a Isaac cuando quiere ponerse en contacto.",
                "tags": ["contacto", "captación-de-leads"],
            },
        ],
    })


def _check_bearer_token(authorization: str | None):
    expected = os.getenv("CV_AGENT_API_KEY")
    if not expected:
        return  # no key configured — open endpoint (local dev only)
    provided = (authorization or "").removeprefix("Bearer ").strip()
    if provided != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing bearer token.")


class ResponsesRequest(BaseModel):
    model: str = "cv_assistant"
    input: str | list = ""
    instructions: str | None = None
    previous_response_id: str | None = None
    conversation: str | None = None
    stream: bool = False

    class Config:
        extra = "ignore"  # tolerate fields we don't support (tools, temperature, reasoning, ...)


@app.post("/v1/responses")
async def create_response(body: ResponsesRequest, authorization: str | None = Header(default=None)):
    _check_bearer_token(authorization)

    budget_error = rate_limit.check_global_budget()
    if budget_error:
        raise HTTPException(status_code=429, detail=budget_error)

    history, query_text = responses_api.parse_input(body.input)
    if not query_text:
        raise HTTPException(status_code=400, detail="No user input found in `input`.")

    session = await responses_api.resolve_session(body.previous_response_id, body.conversation)
    if history:
        # caller replayed the full transcript instead of using previous_response_id/conversation
        await responses_api.replay_history(session, history)
    if body.instructions:
        await responses_api.inject_instructions(session, body.instructions)

    response_id = f"resp_{uuid.uuid4().hex}"

    if body.stream:
        return StreamingResponse(
            responses_api.stream_response_events(response_id, body.model, session, query_text),
            media_type="text/event-stream",
        )

    text, usage = await responses_api.run_turn(session, query_text)
    responses_api.record_response_session(response_id, session.id)
    return JSONResponse(responses_api.build_response_object(response_id, body.model, text, usage))


class ChatRequest(BaseModel):
    visitor_id: str
    message: str


@app.post("/chat")
async def chat(body: ChatRequest):
    limit_error = rate_limit.check_visitor_rate(body.visitor_id) or rate_limit.check_global_budget()
    if limit_error:
        return JSONResponse(status_code=429, content={"message": limit_error})

    session = await session_service.get_or_create_session(body.visitor_id)
    return StreamingResponse(
        chat_stream.stream_chat_events(session, body.message),
        media_type="text/event-stream",
    )
