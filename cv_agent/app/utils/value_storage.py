shared_runner = None
def set_shared_runner(runner):
    global shared_runner
    shared_runner = runner

def get_shared_runner():
    return shared_runner

shared_session_service = None
def set_shared_session_service(session_service):
    global shared_session_service
    shared_session_service = session_service

def get_shared_session_service():
    return shared_session_service

shared_session_ids = {}
def set_session_id(visitor_id: str, session_id: str) -> None:
    """Store the ADK session id for a visitor."""
    global shared_session_ids
    shared_session_ids[visitor_id] = session_id

def get_session_id(visitor_id: str):
    """Return the ADK session id for a visitor, or None."""
    return shared_session_ids.get(visitor_id)

shared_response_sessions = {}
def set_session_for_response(response_id: str, session_id: str) -> None:
    """Map an Open Responses response_id to the ADK session that produced it, for previous_response_id continuation."""
    global shared_response_sessions
    shared_response_sessions[response_id] = session_id

def get_session_for_response(response_id: str):
    """Return the ADK session id for a prior response_id, or None."""
    return shared_response_sessions.get(response_id)
