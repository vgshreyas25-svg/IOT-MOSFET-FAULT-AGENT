"""Split markdown text into chunks and save them safely to ChromaDB."""

from __future__ import annotations

import argparse
from pathlib import Path
import chromadb

DEFAULT_KB_DIR = Path(__file__).resolve().parent / "knowledge_base"
DEFAULT_DB_DIR = Path(__file__).resolve().parent / "chroma_db"


def _validate_chunk_params(chunk_size: int, overlap: int) -> None:
    """Validate chunk_size and overlap bounds before chunking or indexing."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer.")
    if isinstance(overlap, bool) or not isinstance(overlap, int) or overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be an integer >= 0 and < chunk_size.")


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """Split text into overlapping character chunks."""
    _validate_chunk_params(chunk_size, overlap)
    clean = " ".join(text.split())
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]

    step = max(1, chunk_size - overlap)
    chunks: list[str] = []
    for start in range(0, len(clean), step):
        piece = clean[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        if start + chunk_size >= len(clean):
            break
    return chunks


def ingest_directory(
    kb_dir: Path = DEFAULT_KB_DIR,
    db_dir: Path = DEFAULT_DB_DIR,
    collection_name: str = "ece_knowledge",
    chunk_size: int = 500,
    overlap: int = 50,
) -> int:
    """Save .md and .txt files into ChromaDB with idempotent upsert."""
    _validate_chunk_params(chunk_size, overlap)
    kb_path = Path(kb_dir)
    db_path = Path(db_dir)
    db_path.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(db_path))
    collection = client.get_or_create_collection(collection_name)

    if not kb_path.is_dir():
        return collection.count()

    docs, ids, metas = [], [], []
    for path in sorted(kb_path.glob("*")):
        if path.suffix.lower() not in {".md", ".txt"} or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for idx, chunk in enumerate(chunk_text(text, chunk_size=chunk_size, overlap=overlap)):
            docs.append(chunk)
            ids.append(f"{path.name}::chunk_{idx}")
            metas.append({"source": path.name, "chunk_index": idx})

    # Rebuild collection cleanly so deleted or shortened files leave no orphaned chunks.
    if collection.count() > 0:
        client.delete_collection(collection_name)
        collection = client.get_or_create_collection(collection_name)

    if docs:
        collection.upsert(documents=docs, ids=ids, metadatas=metas)
    return collection.count()


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest ECE knowledge base into ChromaDB.")
    parser.add_argument("--kb-dir", type=Path, default=DEFAULT_KB_DIR)
    parser.add_argument("--db-dir", type=Path, default=DEFAULT_DB_DIR)
    args = parser.parse_args()

    total = ingest_directory(args.kb_dir, args.db_dir)
    print(f"Ingestion complete. Collection 'ece_knowledge' now holds {total} chunks.")


if __name__ == "__main__":
    main()
