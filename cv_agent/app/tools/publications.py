import json
import os

import weaviate
from weaviate.classes.init import Auth
from weaviate.classes.query import MetadataQuery

COLLECTION_NAME = "CVKnowledgeBase"


def _get_client() -> weaviate.WeaviateClient:
    return weaviate.connect_to_weaviate_cloud(
        cluster_url=os.getenv("WEAVIATE_URL"),
        auth_credentials=Auth.api_key(os.getenv("WEAVIATE_API_KEY")),
        skip_init_checks=True,
    )


def consult_publications(query: str) -> dict:
    """
    Searches the full text of the thesis and published papers/abstracts using
    semantic similarity. Use this for anything beyond the one-line summary in
    projects.md — methodology, results, findings, discussion.

    Args:
        query: Natural language description of the information you're looking for.

    Returns:
        dict: {"status": "success", "chunks": [...]} with matching passages
            (each carries source, title, doc_type, content, certainty), or
            {"status": "error", "message": ...} on failure.
    """
    client = None
    try:
        client = _get_client()
        collection = client.collections.get(COLLECTION_NAME)
        result = collection.query.near_text(
            query=query,
            limit=4,
            return_metadata=MetadataQuery(certainty=True),
        )
        chunks = [
            {
                "source": obj.properties.get("source"),
                "title": obj.properties.get("title"),
                "doc_type": obj.properties.get("doc_type"),
                "content": obj.properties.get("chunk_text"),
                "certainty": obj.metadata.certainty,
            }
            for obj in result.objects
        ]
        print(json.dumps({"type": "consult_publications", "query": query, "chunks_found": len(chunks)}))
        return {"status": "success", "message": f"Retrieved {len(chunks)} relevant chunk(s).", "chunks": chunks}
    except Exception as e:
        print(json.dumps({"type": "consult_publications", "status": "error", "query": query, "message": str(e)}))
        return {"status": "error", "message": "An error occurred while searching the thesis/publications."}
    finally:
        if client:
            client.close()
