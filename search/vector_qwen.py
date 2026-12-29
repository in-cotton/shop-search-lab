"""미션 4 실험: 벡터 검색의 임베딩 모델을 Qwen3-Embedding-0.6B로 바꾼 것.

원래 data/shop.db는 건드리지 않고 복사본 data/shop_qwen.db에 벡터를 저장한다.
조각(chunks)이 바뀌면 data/shop_qwen.db를 지우고 다시 실행한다.
"""

import shutil
import sqlite3

import sqlite_vec
import torch
from sentence_transformers import SentenceTransformer

from db.connect import DB_PATH

QWEN_DB = DB_PATH.with_name("shop_qwen.db")
MAX_CHUNKS = 10  # 상품 하나의 조각이 여러 개 나올 수 있어 k의 몇 배를 가져올지

# 원래 1024차원이지만 앞의 384개만 써서 db/schema.sql의 float[384]에 맞춘다
# 기본값(bfloat16)은 CPU에서 매우 느리고 덜 정확해서 float32로 불러온다
model = SentenceTransformer(
    "Qwen/Qwen3-Embedding-0.6B", truncate_dim=384, model_kwargs={"dtype": torch.float32}
)


def connect(path=QWEN_DB) -> sqlite3.Connection:
    """실험용 DB를 열고 sqlite-vec를 켠다."""
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    return conn


def embed_docs(texts: list[str]):
    """조각을 벡터로 바꾼다. Qwen은 문서 앞에 아무것도 붙이지 않는다."""
    return model.encode(texts, batch_size=8, normalize_embeddings=True).astype("float32")


def embed_query(query: str):
    """질문을 벡터로 바꾼다. 모델에 들어 있는 질문용 안내문(query)을 앞에 붙인다."""
    return model.encode(query, prompt_name="query", normalize_embeddings=True).astype("float32")


def make_db() -> None:
    """shop.db를 복사해 벡터만 새로 만든다. 다 끝난 뒤에 이름을 바꿔, 중간에 멈춰도 옛 벡터가 남지 않게 한다."""
    if QWEN_DB.exists():
        return
    temp = QWEN_DB.with_suffix(".tmp")
    shutil.copy(DB_PATH, temp)
    conn = connect(temp)
    chunks = conn.execute("SELECT id, body FROM chunks").fetchall()
    vectors = embed_docs([body for _, body in chunks])
    with conn:
        conn.execute("DELETE FROM chunks_vec")
        rows = [(chunk_id, v.tobytes()) for (chunk_id, _), v in zip(chunks, vectors)]
        conn.executemany("INSERT INTO chunks_vec (rowid, embedding) VALUES (?, ?)", rows)
    conn.close()
    temp.replace(QWEN_DB)
    print(f"벡터 {len(rows)}개를 만들어 {QWEN_DB.name}에 저장했습니다.")


def search(query: str, k: int = 5) -> list[str]:
    """질문과 뜻이 가까운 상품부터 k개를 돌려준다."""
    conn = connect()
    rows = conn.execute(
        """SELECT c.product_id
           FROM chunks_vec v JOIN chunks c ON c.id = v.rowid
           WHERE v.embedding MATCH ? AND k = ?
           ORDER BY v.distance""",
        (embed_query(query).tobytes(), k * MAX_CHUNKS),
    ).fetchall()
    conn.close()
    return list(dict.fromkeys(pid for (pid,) in rows))[:k]  # 같은 상품은 한 번만


make_db()
