"""미션 4 실험: my_best.py와 규칙은 같고 임베딩 모델만 Qwen3-Embedding-0.6B로 바꾼 검색.

벡터 검색에 상품 코드, 가격·카테고리 조건, 키워드 점수를 더한 검색.

1. 상품 코드가 있으면 products.sku로 바로 찾는다.
2. "있어요?", "얼마예요?" 같은 손님 말투를 떼고, 가격과 카테고리 조건을 읽어 SQL로 거른다.
3. 남은 상품을 벡터 점수와 키워드 점수를 섞고, 질문이 찾는 종류의 상품에 점수를 더해 줄 세운다.
   "가장 비싼/싼"이면 가격 순서로 세운다.
"""

import math
import re

from search.vector_qwen import connect, embed_query

KEYWORD_WEIGHT = 0.2  # 키워드 점수의 비율. 나머지는 벡터 점수
TYPE_BONUS = 0.2  # 질문이 찾는 종류의 상품에 더하는 점수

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
# 카테고리를 부르는 일상말. 카테고리 이름 자체는 products에서 읽는다
CATEGORY_WORDS = {"옷": "의류", "화장품": "뷰티", "먹거리": "식품", "학용품": "문구"}
FILLER = re.compile(r"(?:(?<!학)용품|제품|상품)\S*|(?<!\S)(?:(?:추천|있|알려|보여|찾|주세요|줘|뭐|무엇|어떤)\S*|(?:거|것|좀)(?!\S))")
JOSA = re.compile(r"(?<=[가-힣]{2})(?:에서|으로|이랑|까지|부터|은|는|이|가|을|를|에|의|로|도|와|과|랑)$")

# "가격이 얼마예요?", "있나요?", "추천해 주세요"처럼 무엇을 찾는지와 상관없는 손님 말투
TONE = re.compile(
    r"(?<!\S)(?:(?:가격|값)\S*\s+(?=얼마))?"
    r"(?:얼마\S*|있(?:어|나|을까|습니까|는지|죠)\S*|파(?:나|는지|시나)\S*|팔(?:아|까|죠)\S*|추천\S*|알려\S*|보여\S*"
    r"|찾(?:아|고|는|습)\S*|구해\S*|해\s*(?:주세요|줘)\S*|주세요\S*|주실\S*|줘\S*|좀|혹시)(?!\S)"
)


def find_sku(conn, query: str) -> list[str]:
    """질문에 있는 상품 코드의 상품을 찾는다."""
    codes = [f"{a.upper()}-{n}" for a, n in SKU.findall(query)]
    return [r[0] for code in codes for r in conn.execute("SELECT id FROM products WHERE sku = ?", (code,))]


def strip_tone(query: str) -> str:
    """손님 말투를 떼고 찾는 것만 남긴다. '모자는 얼마예요?' → '모자'. 남는 말이 없으면 그대로 둔다."""
    text = " ".join(TONE.sub(" ", query).split()).rstrip("?!., ")
    if TONE.search(query):  # 말투 앞에 붙어 있던 조사도 뗀다
        text = re.sub(r"(?<=[가-힣]{2})(?:은|는|을|를|가)$", "", text)
    return text or query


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


def read_category(conn, query: str) -> str | None:
    """질문의 끝말이 카테고리면 돌려준다. '신발 냄새 제거'처럼 앞에서 꾸미는 말은 조건으로 보지 않는다."""
    words = [JOSA.sub("", w.strip("?!.,")) for w in FILLER.sub(" ", query).split()]
    last = words[-1] if words else ""
    for word, category in CATEGORY_WORDS.items():
        if last.endswith(word):  # 여름옷도 옷이다
            return category
    categories = [c for (c,) in conn.execute("SELECT DISTINCT category FROM products")]
    return next((c for c in categories if len(last) >= 2 and c.endswith(last)), None)  # 가전 → 생활가전


def vector_scores(conn, query: str, where: list[str], params: list) -> dict[str, float]:
    """조건에 맞는 상품마다 가장 가까운 조각의 점수를 0~1로 돌려준다."""
    total = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
    sql = f"""SELECT p.id, min(v.distance)
              FROM chunks_vec v JOIN chunks c ON c.id = v.rowid JOIN products p ON p.id = c.product_id
              WHERE v.embedding MATCH ? AND k = ? {''.join(' AND ' + w for w in where)}
              GROUP BY p.id"""
    rows = conn.execute(sql, [embed_query(query).tobytes(), total, *params]).fetchall()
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


def find_type(conn, query: str) -> set[str]:
    """질문이 찾는 종류의 상품을 고른다. 종류는 상품 이름의 끝말이다. '파란 머그컵 2개' → '머그컵'

    한국어는 꾸미는 말이 앞에 오므로 문장의 끝말만 종류와 비교한다. '화분에 꽂을 이름표'는 화분을 찾는 말이 아니다.
    """
    types = {}
    for pid, name in conn.execute("SELECT id, name FROM products"):
        words = [w for w in name.split() if re.fullmatch(r"[가-힣]{2,}", w)]  # 4L, 12색 같은 양은 뺀다
        types[pid] = words[-1] if words else name
    for sentence in re.split(r"[?!.](?=\s|$)", query):
        word = JOSA.sub("", (read_price(strip_tone(sentence))[0].split() or [""])[-1])
        if len(word) < 2:
            continue
        # '머그컵'으로 '유리머그컵'을, '유리머그컵'으로 '머그컵'을 찾는다
        found = {pid for pid, t in types.items() if t.endswith(word)}
        found = found or {pid for pid, t in types.items() if word.endswith(t)}
        if found:
            return found
    return set()


def sort_by_price(conn, query: str, ranked: list[str], expensive: bool) -> list[str]:
    """이름에 질문의 단어가 가장 많이 든 상품만 가격 순서로 세운다. 없으면 뜻이 가까운 5개를 쓴다."""
    products = {pid: (name, price) for pid, name, price in conn.execute("SELECT id, name, price FROM products")}
    words = [JOSA.sub("", w.strip("?!.,")) for w in FILLER.sub(" ", query).split()]
    hits = {pid: sum(w in products[pid][0] for w in words) for pid in ranked}
    top = max(hits.values(), default=0)
    if top:
        ranked = [pid for pid in ranked if hits[pid] == top]
    elif words and not read_category(conn, query):
        ranked = ranked[:5]
    return sorted(ranked, key=lambda pid: products[pid][1], reverse=expensive)


def search(query: str, k: int = 5) -> list[str]:
    """질문에 맞는 상품 ID를 k개까지 돌려준다."""
    conn = connect()
    if found := find_sku(conn, query):
        conn.close()
        return list(dict.fromkeys(found))[:k]
    text, where, params = read_price(strip_tone(query))
    extreme = EXTREME.search(text)
    text = EXTREME.sub(" ", text).strip() or query
    if category := read_category(conn, text):
        where.append("p.category = ?")
        params.append(category)
    words = keyword_scores(conn, text)
    same_type = find_type(conn, query)
    scores = {
        pid: (1 - KEYWORD_WEIGHT) * score + KEYWORD_WEIGHT * words.get(pid, 0) + TYPE_BONUS * (pid in same_type)
        for pid, score in vector_scores(conn, text, where, params).items()
    }
    ranked = sorted(scores, key=scores.get, reverse=True)
    if extreme:
        ranked = sort_by_price(conn, text, ranked, expensive=bool(extreme[1]))
    conn.close()
    return ranked[:k]
