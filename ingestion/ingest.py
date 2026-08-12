"""One-off / re-runnable ingestion: raw_docs/*.pdf -> Weaviate CVKnowledgeBase.

Usage:
    cd ingestion && pip install -r requirements.txt
    python ingest.py            # ingest everything in raw_docs/, except EXCLUDE_FROM_DEFAULT
    python ingest.py --only Isaac Aguilar Tesis-Final.pdf   # re-ingest a single file

Requires .env.ingest at the project root with WEAVIATE_URL and an ADMIN-role
WEAVIATE_API_KEY (the Viewer key in .env can't create collections or write objects).
"""

import argparse
import sys
from pathlib import Path

import fitz  # pymupdf
import weaviate
from dotenv import load_dotenv
from weaviate.classes.config import Configure, DataType, Property
from weaviate.classes.init import Auth
from weaviate.classes.query import Filter

ROOT = Path(__file__).resolve().parent.parent
RAW_DOCS = ROOT / "raw_docs"
COLLECTION_NAME = "CVKnowledgeBase"
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150

# Explicit source -> (doc_type, title) map, so retrieval results carry a
# readable label instead of a raw filename. Files dropped into raw_docs/
# without an entry here still get ingested, defaulted to "article" with the
# filename as title — add them here when you get a chance for a cleaner title.
# Excluded from the default full sweep: consult_publications is for prose
# (thesis/articles), and the CV's facts are already hand-curated and privacy-
# reviewed in cv_agent/knowledge/*.md — an extra raw copy of the CV PDF here
# is redundant and risks re-surfacing anything deliberately left out of those
# .md files (e.g. a phone number). Still ingestable explicitly via --only.
EXCLUDE_FROM_DEFAULT = {"Isaac_Aguilar_CV.pdf"}

MANIFEST: dict[str, tuple[str, str]] = {
    "Isaac_Aguilar_CV.pdf": ("cv", "Curriculum Vitae"),
    "Isaac Aguilar Tesis-Final.pdf": ("thesis", "Tesis"),
    "Artículo_CLAIB2019.pdf": ("article", "CLAIB 2019 paper"),
    "Artículo_CNIB2020.pdf": ("article", "CNIB 2020 paper"),
    "EP-48.pdf": ("article", "EP-48"),
    "PIIS0015028224017163.pdf": ("article", "Fertility and Sterility paper"),
    "PIIS1472648322002267.pdf": ("article", "Reproductive BioMedicine Online paper"),
    "dead093.457.pdf": ("article", "Human Reproduction abstract (dead093.457)"),
    "deag083.545.pdf": ("article", "Human Reproduction abstract (deag083.545)"),
}


def load_credentials() -> tuple[str, str]:
    load_dotenv(ROOT / ".env.ingest")
    import os

    url = os.getenv("WEAVIATE_URL")
    api_key = os.getenv("WEAVIATE_API_KEY")
    if not url or not api_key:
        sys.exit("WEAVIATE_URL / WEAVIATE_API_KEY missing from .env.ingest")
    return url, api_key


def extract_text(path: Path) -> str:
    doc = fitz.open(path)
    try:
        return "\n\n".join(page.get_text("text") for page in doc)
    finally:
        doc.close()


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""

    def flush():
        if current.strip():
            chunks.append(current.strip())

    for para in paragraphs:
        if len(para) > chunk_size:
            flush()
            current = ""
            start = 0
            while start < len(para):
                end = start + chunk_size
                chunks.append(para[start:end].strip())
                start = end - overlap
            continue

        candidate = f"{current}\n{para}".strip() if current else para
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            flush()
            current = para

    flush()
    return chunks


def ensure_collection(client: weaviate.WeaviateClient):
    if client.collections.exists(COLLECTION_NAME):
        return client.collections.get(COLLECTION_NAME)

    return client.collections.create(
        name=COLLECTION_NAME,
        vectorizer_config=Configure.Vectorizer.text2vec_weaviate(),
        properties=[
            Property(name="source", data_type=DataType.TEXT),
            Property(name="doc_type", data_type=DataType.TEXT),
            Property(name="title", data_type=DataType.TEXT),
            Property(name="chunk_index", data_type=DataType.INT),
            Property(name="chunk_text", data_type=DataType.TEXT),
        ],
    )


def ingest_file(collection, path: Path):
    doc_type, title = MANIFEST.get(path.name, ("article", path.stem))

    collection.data.delete_many(where=Filter.by_property("source").equal(path.name))

    text = extract_text(path)
    chunks = chunk_text(text)
    if not chunks:
        print(f"  [skip] {path.name}: no extractable text")
        return 0

    with collection.batch.dynamic() as batch:
        for i, chunk in enumerate(chunks):
            batch.add_object(properties={
                "source": path.name,
                "doc_type": doc_type,
                "title": title,
                "chunk_index": i,
                "chunk_text": chunk,
            })

    failed = len(collection.batch.failed_objects)
    if failed:
        print(f"  [warn] {path.name}: {failed} chunk(s) failed to insert")
    print(f"  [ok] {path.name} ({doc_type}): {len(chunks)} chunks")
    return len(chunks)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Re-ingest a single filename from raw_docs/")
    args = parser.parse_args()

    if args.only:
        targets = [RAW_DOCS / args.only]
        if not targets[0].exists():
            sys.exit(f"{targets[0]} not found")
    else:
        targets = [p for p in sorted(RAW_DOCS.glob("*.pdf")) if p.name not in EXCLUDE_FROM_DEFAULT]
        if not targets:
            sys.exit(f"No PDFs found in {RAW_DOCS}")

    url, api_key = load_credentials()
    client = weaviate.connect_to_weaviate_cloud(
        cluster_url=url,
        auth_credentials=Auth.api_key(api_key),
        skip_init_checks=True,
    )
    try:
        collection = ensure_collection(client)
        print(f"Ingesting {len(targets)} file(s) into '{COLLECTION_NAME}':")
        total = sum(ingest_file(collection, p) for p in targets)
        print(f"Done. {total} chunk(s) total.")
    finally:
        client.close()


if __name__ == "__main__":
    main()
