import json

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

from cv_agent.app.utils import value_storage

APP_NAME = "CV_AGENT"


def build():
    from cv_agent.app.cv_assistant.agent import root_agent

    session_service = InMemorySessionService()
    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=session_service)
    value_storage.set_shared_runner(runner)
    value_storage.set_shared_session_service(session_service)
    print(json.dumps({"type": "startup", "message": "Session service and runner initialized."}))


async def get_or_create_session(visitor_id: str):
    session_service = value_storage.get_shared_session_service()
    session_id = value_storage.get_session_id(visitor_id)

    if session_id:
        session = await session_service.get_session(app_name=APP_NAME, user_id=visitor_id, session_id=session_id)
        if session is not None:
            return session

    # no live session for this visitor (first message, or the process restarted) — start fresh
    session = await session_service.create_session(app_name=APP_NAME, user_id=visitor_id)
    value_storage.set_session_id(visitor_id, session.id)
    print(json.dumps({"type": "session_init", "visitor_id": visitor_id, "session_id": session.id}))
    return session
