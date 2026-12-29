"""미션 1에서 만든 조각(data/chunks.json)을 chunks 표에 넣는다.

사용법: python db/load_chunks.py

이미 들어 있으면 다시 넣지 않는다. 조각을 바꿨으면 python db/load_data.py 로 비운 뒤 다시 실행한다.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from db.connect import connect  # noqa: E402


def find_section(body: str, page: str) -> str:
    """조각의 문장이 상세 페이지의 어느 구역에서 왔는지 찾는다. 여러 곳이면 쉼표로 잇는다."""
    text = body.split("] ", 1)[1]  # [상품 이름 · 카테고리 · 가격] 머리말을 뺀다
    sentences = [s.removeprefix("- ") for s in re.split(r"(?<=[.!?])\s+|\n+", text)]
    titles = []
    for block in page.split("\n## ")[1:]:
        title, _, content = block.partition("\n")
        if any(s in content for s in sentences):
            titles.append(title.strip())
    return ", ".join(titles)


def main() -> None:
    conn = connect()
    count = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    if count:
        print(f"조각 {count}개가 이미 들어 있어 넣지 않습니다.")
        return
    pages = dict(conn.execute("SELECT product_id, body FROM pages"))
    chunks = json.loads((ROOT / "data" / "chunks.json").read_text(encoding="utf-8"))
    rows = [(c["product_id"], find_section(c["body"], pages[c["product_id"]]), c["body"]) for c in chunks]
    with conn:
        conn.executemany("INSERT INTO chunks (product_id, section, body) VALUES (?, ?, ?)", rows)
    print(f"조각 {len(rows)}개를 넣었습니다.")


if __name__ == "__main__":
    main()
