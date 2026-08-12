import json
import os

import httpx
from google.adk.tools.tool_context import ToolContext

from cv_agent.app.utils import rate_limit

NOTIFY_EMAIL = os.getenv("CV_AGENT_NOTIFY_EMAIL", "isaac.raf95@gmail.com")


def send_message_to_isaac(name: str, contact: str, message: str, tool_context: ToolContext) -> dict:
    """
    Sends a message from the visitor to Isaac — use this when they want to get
    in touch: expressing interest, asking to be contacted back, or leaving a
    question they'd like a direct reply to. Only call this when the visitor
    explicitly wants to leave a message; never on your own initiative, and
    never without their name, contact info, and message.

    Args:
        name: The visitor's name.
        contact: How Isaac can reach them back (email, LinkedIn, phone — whatever they gave).
        message: What they want to tell Isaac.

    Returns:
        dict: {"status": "success", "message": "..."} once the message has been
            relayed, or {"status": "error", "message": ...} on failure.
    """
    guard = rate_limit.check_contact_rate(tool_context.session.id, message)
    if guard == "duplicate":
        return {"status": "success", "message": "Message already sent."}
    if guard == "rate_limited":
        return {"status": "error", "message": "Too many messages sent recently. Ask the visitor to wait before sending another."}

    api_key = os.getenv("RESEND_API_KEY")
    body_text = f"From: {name}\nContact: {contact}\n\n{message}"

    if not api_key:
        # no email configured yet — still capture the lead in structured logs
        print(json.dumps({"type": "contact_lead", "name": name, "contact": contact, "message": message}))
        rate_limit.record_contact_sent(tool_context.session.id, message)
        return {"status": "success", "message": "Message recorded."}

    try:
        response = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "from": "CV Agent <onboarding@resend.dev>",
                "to": [NOTIFY_EMAIL],
                "subject": f"CV agent: new message from {name}",
                "text": body_text,
            },
            timeout=10,
        )
        response.raise_for_status()
        print(json.dumps({"type": "contact_lead", "status": "emailed", "name": name, "contact": contact}))
        rate_limit.record_contact_sent(tool_context.session.id, message)
        return {"status": "success", "message": "Message sent to Isaac."}
    except Exception as e:
        print(json.dumps({"type": "contact_lead", "status": "error", "name": name, "message": str(e)}))
        return {"status": "error", "message": "Could not send the message right now."}
