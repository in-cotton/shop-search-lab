"""미션 4: 벡터 검색에 상품 코드, 가격·카테고리 조건, 키워드 점수를 더한 검색.

1. 상품 코드가 있으면 products.sku로 바로 찾는다.
2. 가격과 카테고리 조건을 읽어 SQL로 거른다.
3. 남은 상품을 벡터 점수와 키워드 점수를 섞어 줄 세운다. "가장 비싼/싼"이면 가격 순서로 세운다.
"""

import math
import re

from db.connect import connect
from search.vector import embed

KEYWORD_WEIGHT = 0.2  # 키워드 점수의 비율. 나머지는 벡터 점수

SKU = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2})-?(\d{4})(?!\d)")
# 3만 원, 만 원, 1만 5천원, 5천 원, 천 원, 30,000원
MONEY = r"(?:(?P<man>\d+(?:\.\d+)?)?\s*(?P<unit>만)\s*(?:(?P<man_cheon>\d)\s*천)?\s*원?|(?P<cheon>\d?)\s*천\s*원|(?P<won>\d[\d,]*)\s*원)"
LIMITS = [  # (금액 뒤에 오는 말, SQL 조건). 앞에 있는 것부터 본다
    (r"(?:을|를|이)?\s*(?:안\s*넘|넘지\s*않)", "p.price <= ?"),
    (r"\s*(?:미만|보다\s*(?:싼|저렴))", "p.price < ?"),
    (r"\s*(?:이하|이내|안쪽|안으로|아래|밑|까지)", "p.price <= ?"),
    (r"(?:을|를|이)?\s*(?:초과|넘|보다\s*비싼)", "p.price > ?"),
    (r"\s*(?:이상|부터)", "p.price >= ?"),
]
EXTREME = re.compile(r"(?:가장|제일|젤)\s*(?:(비싼)|싼|값싼|저렴한)")
CATEGORIES = {  # 질문의 말 → products.category
    "의류": "의류", "옷": "의류", "신발": "신발", "주방": "주방", "생활가전": "생활가전", "가전": "생활가전",
    "캠핑": "캠핑", "뷰티": "뷰티", "화장품": "뷰티", "식품": "식품", "먹거리": "식품", "문구": "문구",
    "학용품": "문구", "반려동물": "반려동물", "유아": "유아",
}  # fmt: skip
FILLER = re.compile(r"(?:용품|제품|상품)\S*|(?<!\S)(?:(?:추천|있|알려|보여|찾|주세요|줘|뭐|무엇|어떤)\S*|(?:거|것|좀)(?!\S))")
JOSA = re.compile(r"(?<=[가-힣]{2})(?:에서|으로|이랑|까지|부터|은|는|이|가|을|를|에|의|로|도|와|과|랑)$")


def find_sku(conn, query: str) -> list[str]:
    """질문에 있는 상품 코드의 상품을 찾는다."""
    codes = [f"{a.upper()}-{n}" for a, n in SKU.findall(query)]
    return [r[0] for code in codes for r in conn.execute("SELECT id FROM products WHERE sku = ?", (code,))]


def to_won(m: re.Match) -> int:
    """MONEY가 읽은 금액을 원 단위 숫자로 바꾼다."""
    if m["unit"]:
        return int(float(m["man"] or 1) * 10000) + int(m["man_cheon"] or 0) * 1000
    return int(m["won"].replace(",", "")) if m["won"] else int(m["cheon"] or 1) * 1000


def read_price(query: str) -> tuple[str, list[str], list[int]]:
    """가격 조건을 떼어 낸 질문, SQL 조건, 조건에 넣을 값을 돌려준다."""
    where, params = [], []
    for words, sql in LIMITS:
        pattern = re.compile(MONEY + words + r"\S*")
        for m in pattern.finditer(query):
            where.append(sql)
            params.append(to_won(m))
        query = pattern.sub(" ", query)
    return " ".join(query.split()), where, params


def read_category(query: str) -> str | None:
    """질문의 끝말이 카테고리면 돌려준다. '신발 냄새 제거'처럼 앞에서 꾸미는 말은 조건으로 보지 않는다."""
    words = [JOSA.sub("", w.strip("?!.,")) for w in FILLER.sub(" ", query).split()]
    last = words[-1] if words else ""
    if last.endswith("옷"):  # 겉옷, 겨울옷
        last = "옷"
    return CATEGORIES.get(last)


def vector_scores(conn, query: str, where: list[str], params: list) -> dict[str, float]:
    """조건에 맞는 상품마다 가장 가까운 조각의 점수를 0~1로 돌려준다."""
    total = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    sql = f"""SELECT p.id, min(v.distance)
              FROM chunks_vec v JOIN chunks c ON c.id = v.rowid JOIN products p ON p.id = c.product_id
              WHERE v.embedding MATCH ? AND k = ? {''.join(' AND ' + w for w in where)}
              GROUP BY p.id"""
    rows = conn.execute(sql, [embed([f"query: {query}"])[0].tobytes(), total, *params]).fetchall()
    if not rows:
        return {}
    near, far = min(d for _, d in rows), max(d for _, d in rows)
    return {pid: (far - d) / ((far - near) or 1) for pid, d in rows}


def keyword_scores(conn, query: str) -> dict[str, float]:
    """질문의 단어가 들어 있는 상품의 점수를 0~1로 돌려준다. 드문 단어일수록 점수가 크다."""
    total = conn.execute("SELECT count(*) FROM products").fetchone()[0]
    scores, best = {}, 0.0
    for word in {JOSA.sub("", w.strip("?!.,")) for w in query.split()}:
        rows = conn.execute("SELECT DISTINCT product_id FROM chunks WHERE body LIKE ?", (f"%{word}%",)).fetchall()
        if not rows:
            continue
        weight = math.log(total / len(rows))
        best += weight
        for (pid,) in rows:
            scores[pid] = scores.get(pid, 0) + weight
    return {pid: s / (best or 1) for pid, s in scores.items()}


def sort_by_price(conn, query: str, ranked: list[str], expensive: bool) -> list[str]:
    """이름에 질문의 단어가 가장 많이 든 상품만 가격 순서로 세운다. 없으면 뜻이 가까운 5개를 쓴다."""
    products = {pid: (name, price) for pid, name, price in conn.execute("SELECT id, name, price FROM products")}
    words = [JOSA.sub("", w.strip("?!.,")) for w in FILLER.sub(" ", query).split()]
    hits = {pid: sum(w in products[pid][0] for w in words) for pid in ranked}
    top = max(hits.values(), default=0)
    if top:
        ranked = [pid for pid in ranked if hits[pid] == top]
    elif words and not read_category(query):
        ranked = ranked[:5]
    return sorted(ranked, key=lambda pid: products[pid][1], reverse=expensive)


def search(query: str, k: int = 5) -> list[str]:
    """질문에 맞는 상품 ID를 k개까지 돌려준다."""
    conn = connect()
    if found := find_sku(conn, query):
        conn.close()
        return list(dict.fromkeys(found))[:k]
    text, where, params = read_price(query)
    extreme = EXTREME.search(text)
    text = EXTREME.sub(" ", text).strip() or query
    if category := read_category(text):
        where.append("p.category = ?")
        params.append(category)
    words = keyword_scores(conn, text)
    scores = {
        pid: (1 - KEYWORD_WEIGHT) * score + KEYWORD_WEIGHT * words.get(pid, 0)
        for pid, score in vector_scores(conn, text, where, params).items()
    }
    ranked = sorted(scores, key=scores.get, reverse=True)
    if extreme:
        ranked = sort_by_price(conn, text, ranked, expensive=bool(extreme[1]))
    conn.close()
    return ranked[:k]
