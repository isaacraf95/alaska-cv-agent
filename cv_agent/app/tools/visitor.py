from google.adk.tools.tool_context import ToolContext


def remember_visitor_name(name: str, tool_context: ToolContext) -> dict:
    """
    Saves the visitor's name in this session, so it can be used to address
    them personally for the rest of the conversation. Call this once, right
    after a visitor tells you their name.

    Args:
        name: The name the visitor gave.

    Returns:
        dict: {"status": "success"}.
    """
    tool_context.state["visitor_name"] = name
    return {"status": "success"}
