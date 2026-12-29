"""미션 2: 키워드 검색. 질문의 단어가 글자 그대로 들어 있는 조각을 SQL LIKE로 찾는다.

먼저 python db/load_chunks.py 로 조각을 넣어 둔다.
"""

from db.connect import connect


def search(query: str, k: int = 5) -> list[str]:
    """질문의 단어가 많이 들어 있는 상품부터 k개를 돌려준다."""
    words = query.split()
    if not words:
        return []
    # 조각에는 상품 코드가 없어서 products 표의 코드(sku)를 앞에 붙여 함께 찾는다
    hit = " + ".join("(p.sku || ' ' || c.body LIKE ?)" for _ in words)
    # 한 조각에 단어가 많이 모인 상품이 먼저, 같으면 단어가 여러 조각에 나온 상품이 먼저다
    sql = f"""
        SELECT product_id FROM (
            SELECT c.product_id, {hit} AS hit
            FROM chunks c JOIN products p ON p.id = c.product_id
        )
        GROUP BY product_id HAVING max(hit) > 0
        ORDER BY max(hit) DESC, sum(hit) DESC, product_id
        LIMIT ?"""
    conn = connect()
    rows = conn.execute(sql, [f"%{w}%" for w in words] + [k]).fetchall()
    conn.close()
    return [pid for (pid,) in rows]
