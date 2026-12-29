"""미션 3: 벡터 검색. 질문과 뜻이 가까운 조각을 sqlite-vec로 찾는다.

먼저 python db/load_chunks.py 로 조각을 넣어 둔다.
조각의 벡터는 처음 한 번만 만들어 chunks_vec 표에 저장하고 다시 쓴다.
"""

from sentence_transformers import SentenceTransformer

from db.connect import connect

MAX_CHUNKS = 10  # 상품 하나의 조각이 여러 개 나올 수 있어 k의 몇 배를 가져올지

model = SentenceTransformer("dragonkue/multilingual-e5-small-ko")


def embed(texts: list[str]):
    """글마다 숫자 384개(벡터)로 바꾼다."""
    return model.encode(texts, normalize_embeddings=True).astype("float32")


def save_vectors() -> None:
    """chunks_vec 가 비어 있을 때만 조각의 벡터를 만들어 저장한다."""
    conn = connect()
    if conn.execute("SELECT count(*) FROM chunks_vec").fetchone()[0] == 0:
        chunks = conn.execute("SELECT id, body FROM chunks").fetchall()
        if not chunks:
            raise SystemExit("조각이 없습니다. python db/load_chunks.py 를 먼저 실행하세요.")
        vectors = embed([f"passage: {body}" for _, body in chunks])
        rows = [(chunk_id, v.tobytes()) for (chunk_id, _), v in zip(chunks, vectors)]
        with conn:
            conn.executemany("INSERT INTO chunks_vec (rowid, embedding) VALUES (?, ?)", rows)
        print(f"벡터 {len(rows)}개를 만들어 저장했습니다.")
    conn.close()


def search(query: str, k: int = 5) -> list[str]:
    """질문과 뜻이 가까운 상품부터 k개를 돌려준다."""
    conn = connect()
    rows = conn.execute(
        """SELECT c.product_id
           FROM chunks_vec v JOIN chunks c ON c.id = v.rowid
           WHERE v.embedding MATCH ? AND k = ?
           ORDER BY v.distance""",
        (embed([f"query: {query}"])[0].tobytes(), k * MAX_CHUNKS),
    ).fetchall()
    conn.close()
    return list(dict.fromkeys(pid for (pid,) in rows))[:k]  # 같은 상품은 한 번만


save_vectors()
