"""Bounded byte-offset reads of local worker output."""
from pathlib import Path


def read_log(path: Path, offset: int, limit: int = 65536) -> dict:
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 65536:
        raise ValueError("invalid log cursor or size")
    if not path.is_file():
        return {"text": "", "next_offset": offset, "has_more": False}
    with path.open("rb") as source:
        source.seek(offset)
        content = source.read(limit)
        more = bool(source.read(1))
    return {"text": content.decode("utf-8", errors="replace"), "next_offset": offset + len(content), "has_more": more}
