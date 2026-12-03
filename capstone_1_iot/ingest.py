"""Capstone 1 (IoT Fleet): Section-aware, hash-checked ChromaDB ingestion."""

from __future__ import annotations

import hashlib
from pathlib import Path
import chromadb

BASE_DIR = Path(__file__).resolve().parent
_CLIENT_CACHE: dict[str, chromadb.ClientAPI] = {}


def get_chroma_client(db_dir: Path) -> chromadb.ClientAPI:
    """Return a cached PersistentClient for db_dir to avoid repeated ONNX/SQLite init."""
    key = str(db_dir.resolve())
    client = _CLIENT_CACHE.get(key)
    if client is None:
        client = chromadb.PersistentClient(path=str(db_dir))
        _CLIENT_CACHE[key] = client
    return client


def _compute_kb_hash(md_files: list[Path]) -> str:
    hasher = hashlib.sha256()
    for path in md_files:
        hasher.update(path.name.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(path.read_bytes())
        hasher.update(b"\0")
    return hasher.hexdigest()


def _chunk_markdown_by_section(path: Path) -> list[str]:
    sections: list[str] = []
    current: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#") and current:
            sections.append("\n".join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("\n".join(current))
    return [sec for sec in sections if len(sec) > 10]


def ingest_domain_kb(data_dir: Path | None = None, db_dir: Path | None = None) -> int:
    data_dir = data_dir or (BASE_DIR / "data")
    db_dir = db_dir or (BASE_DIR / "capstone_memory")
    db_dir.mkdir(parents=True, exist_ok=True)

    md_files = sorted(data_dir.glob("*.md"))
    kb_hash = _compute_kb_hash(md_files)
    hash_file = db_dir / ".kb_hash"
    count_file = db_dir / ".kb_count"

    if (
        hash_file.is_file()
        and count_file.is_file()
        and (db_dir / "chroma.sqlite3").is_file()
        and hash_file.read_text(encoding="utf-8").strip() == kb_hash
    ):
        cached_count = int(count_file.read_text(encoding="utf-8").strip() or "0")
        if cached_count > 0:
            return cached_count

    client = get_chroma_client(db_dir)
    col = client.get_or_create_collection("iot_specs")

    # Rebuild collection cleanly when specs change so deleted/edited sections leave no orphans.
    if col.count() > 0:
        client.delete_collection("iot_specs")
        col = client.get_or_create_collection("iot_specs")

    docs, ids, metas = [], [], []
    for p in md_files:
        for idx, section in enumerate(_chunk_markdown_by_section(p)):
            docs.append(section)
            ids.append(f"{p.name}::sec_{idx}")
            metas.append({"source": p.name})

    if docs:
        col.upsert(documents=docs, ids=ids, metadatas=metas)
    total = col.count()
    hash_file.write_text(kb_hash, encoding="utf-8")
    count_file.write_text(str(total), encoding="utf-8")
    return total


if __name__ == "__main__":
    print(f"Indexed {ingest_domain_kb()} IoT spec sections.")
