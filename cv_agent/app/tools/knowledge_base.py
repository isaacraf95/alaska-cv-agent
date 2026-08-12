import json
import re
from pathlib import Path

KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent.parent / "knowledge"

# doc id -> filename, the only ids the agent should ever pass as `doc`
DOCS = {
    "profile": "profile.md",
    "experience": "experience.md",
    "projects": "projects.md",
    "skills": "skills.md",
}


def _resolve(doc: str) -> Path:
    filename = DOCS.get(doc)
    if not filename:
        raise ValueError(f"Unknown doc '{doc}'. Valid ids: {list(DOCS)}")
    return KNOWLEDGE_DIR / filename


def _read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def kb_get_outline(doc: str) -> dict:
    """
    Returns a heading outline (with line numbers) for one knowledge base document.

    Use this first to see a document's structure before reading a specific
    section with kb_read_lines.

    Args:
        doc: One of "profile", "experience", "projects", "skills".

    Returns:
        dict: {"status": "success", "content": <line-numbered outline>} on
            success, or {"status": "error", "message": ...} on failure.
    """
    try:
        path = _resolve(doc)
        lines = _read_lines(path)
        pattern = re.compile(r"^(#{1,6})\s+(.+)")
        outline = [f"[Outline of {path.name}]\n"]
        for i, line in enumerate(lines, 1):
            match = pattern.match(line)
            if match:
                indent = "  " * (len(match.group(1)) - 1)
                outline.append(f"{i:>4}  {indent}{match.group(1)} {match.group(2)}")
        return {"status": "success", "content": "\n".join(outline)}
    except ValueError as e:
        # unknown doc id — agent-fixable, safe to return as-is
        return {"status": "error", "message": str(e)}
    except Exception as e:
        print(json.dumps({"type": "kb_get_outline", "status": "error", "doc": doc, "message": str(e)}))
        return {"status": "error", "message": "Unable to access the knowledge base."}


def kb_read_lines(doc: str, start_line: int, end_line: int) -> dict:
    """
    Reads a specific line range from a knowledge base document.

    Args:
        doc: One of "profile", "experience", "projects", "skills".
        start_line: First line to read (1-indexed, inclusive).
        end_line: Last line to read (1-indexed, inclusive).

    Returns:
        dict: {"status": "success", "content": <requested lines with line
            numbers>} on success, or {"status": "error", "message": ...} when
            the input is invalid or the file cannot be read.
    """
    try:
        path = _resolve(doc)
        lines = _read_lines(path)
        start_line = max(1, int(start_line))
        end_line = min(len(lines), int(end_line))
        if end_line < start_line:
            # agent-fixable misuse — surface the specific reason so it can retry
            return {"status": "error", "message": f"end_line ({end_line}) must be >= start_line ({start_line})."}
        selected = lines[start_line - 1:end_line]
        numbered = "\n".join(f"{start_line + i}\t{line}" for i, line in enumerate(selected))
        return {"status": "success", "content": numbered}
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    except Exception as e:
        print(json.dumps({"type": "kb_read_lines", "status": "error", "doc": doc, "message": str(e)}))
        return {"status": "error", "message": "Unable to access the knowledge base."}


def kb_search(pattern: str, doc: str = "", context_lines: int = 2) -> dict:
    """
    Searches the knowledge base for a keyword or regex pattern.

    Args:
        pattern: Text or regular expression to search for.
        doc: Restrict the search to one doc ("profile", "experience",
            "projects", "skills"). Leave empty to search all four.
        context_lines: Number of surrounding lines to include per match.

    Returns:
        dict: {"status": "success", "content": <matching sections with line
            numbers>} on success (content notes when there are no matches), or
            {"status": "error", "message": ...} on failure.
    """
    try:
        docs_to_search = [doc] if doc else list(DOCS)
        regex = re.compile(pattern, re.IGNORECASE)
        results = []
        for doc_id in docs_to_search:
            path = _resolve(doc_id)
            lines = _read_lines(path)
            match_indices = [i for i, line in enumerate(lines) if regex.search(line)]
            if not match_indices:
                continue
            results.append(f"--- {path.name} ---")
            for idx in match_indices:
                start = max(0, idx - context_lines)
                end = min(len(lines) - 1, idx + context_lines)
                for i in range(start, end + 1):
                    marker = ">>>" if regex.search(lines[i]) else "   "
                    results.append(f"{marker} {i + 1}\t{lines[i]}")
        if not results:
            return {"status": "success", "content": f"No matches found for '{pattern}'."}
        return {"status": "success", "content": "\n".join(results)}
    except re.error as e:
        # agent-fixable misuse — the supplied pattern is invalid
        return {"status": "error", "message": f"Invalid regex pattern: {e}"}
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    except Exception as e:
        print(json.dumps({"type": "kb_search", "status": "error", "doc": doc, "message": str(e)}))
        return {"status": "error", "message": "Unable to access the knowledge base."}
