"""미션 1: LLM에게 상세 페이지를 검색용 조각으로 자르게 한다.

    python -X utf8 chunk.py

- Windows에서는 -X utf8 을 꼭 붙인다. 없으면 llm.py가 LLM의 한글 답을 cp949로 읽다가 실패한다.
- 결과는 data/chunks.json에 저장한다. 이미 있으면 LLM을 부르지 않고 검사만 한다.
- FAKE_LLM=1 이면 ## 제목별로 자른 가짜 조각을 data/chunks_fake.json에 저장한다.
"""

import csv
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from llm import ask

DATA = Path(__file__).parent / "data"
FAKE = os.environ.get("FAKE_LLM") == "1"
OUT = DATA / ("chunks_fake.json" if FAKE else "chunks.json")
BATCH = 5  # 한 번에 보내는 상품 수
WORKERS = 4  # 동시에 보내는 묶음 수
MAX_LEN = 400  # 머리말을 포함한 조각의 최대 글자 수

RULES = """아래 쇼핑몰 상세 페이지들을 검색용 조각으로 잘라 주세요.

규칙:
1. 뜻이 한 덩어리인 단위로 나누고, 한 조각은 머리말을 포함해 400자를 넘지 않는다.
2. 원문 문장을 바꾸지 말고 그대로 옮긴다. 요약하거나 말을 더하지 않는다.
3. 모든 상품에 똑같은 배송·교환 안내는 뺀다.
4. 조각마다 맨 앞에 [상품 이름 · 카테고리 · 가격] 머리말을 붙인다. 상품마다 적어 둔 머리말을 그대로 쓴다.
5. JSON으로만 답한다: [{"product_id": "P001", "body": "[린넨 와이드 팬츠 · 의류 · 39,000원] ..."}]

모든 상품에서 조각을 하나 이상 만든다."""


def load_products() -> list[dict]:
    """상품마다 ID, 머리말, 상세 페이지 원문을 읽는다."""
    products = []
    with open(DATA / "products.csv", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            header = f"[{row['name']} · {row['category']} · {int(row['price']):,}원]"
            page = (DATA / "pages" / f"{row['id']}.md").read_text(encoding="utf-8")
            products.append({"id": row["id"], "header": header, "page": page})
    return products


def make_prompt(batch: list[dict]) -> str:
    """규칙 뒤에 묶음의 상세 페이지를 붙인다."""
    pages = [f"=== {p['id']} ===\n머리말: {p['header']}\n{p['page']}" for p in batch]
    return RULES + "\n\n" + "\n\n".join(pages)


def parse_answer(answer: str, batch: list[dict]) -> list[dict]:
    """LLM의 답에서 JSON 목록을 꺼낸다. ```json 으로 감싼 답도 읽는다."""
    fenced = re.search(r"```(?:json)?\s*(.*)```", answer, re.DOTALL)
    text = fenced.group(1) if fenced else answer
    chunks = json.loads(text[text.index("[") : text.rindex("]") + 1])
    ids = {p["id"] for p in batch}
    if not chunks or any(c["product_id"] not in ids for c in chunks):
        raise ValueError("조각이 없거나 묶음에 없는 상품 ID가 있습니다.")
    return [{"product_id": c["product_id"], "body": c["body"].strip()} for c in chunks]


def fake_chunks(batch: list[dict]) -> list[dict]:
    """LLM 없이 ## 제목별로 자른다. 배송과 교환은 뺀다."""
    chunks = []
    for p in batch:
        for part in p["page"].split("\n## ")[1:]:
            title, text = part.split("\n", 1)
            if title.strip() != "배송과 교환":
                chunks.append({"product_id": p["id"], "body": f"{p['header']} {text.strip()}"})
    return chunks


def cut_batch(batch: list[dict]) -> list[dict]:
    """묶음 하나를 자른다. 실패하면 한 번 더 해 보고, 또 실패하면 빈 목록을 돌려준다."""
    name = f"{batch[0]['id']}~{batch[-1]['id']}"
    for attempt in (1, 2):
        try:
            answer = ask(make_prompt(batch))
            chunks = fake_chunks(batch) if FAKE else parse_answer(answer, batch)
            print(f"{name}: 조각 {len(chunks)}개")
            return chunks
        except Exception as e:  # 로그인, 시간 초과, JSON 오류 등 무엇이든 다시 시도한다
            print(f"{name}: {attempt}번째 실패 ({type(e).__name__}: {str(e)[-200:]})")
    return []


def make_chunks(products: list[dict]) -> list[dict]:
    """상품을 묶어 여러 묶음을 동시에 자른다. 순서는 상품 순서 그대로다."""
    batches = [products[i : i + BATCH] for i in range(0, len(products), BATCH)]
    with ThreadPoolExecutor(WORKERS) as pool:
        return [c for chunks in pool.map(cut_batch, batches) for c in chunks]


def squeeze(text: str) -> str:
    """모든 공백을 지운다. 띄어쓰기와 줄바꿈 차이는 무시하고 비교하려는 것이다."""
    return re.sub(r"\s+", "", text)


def split_sentences(text: str) -> list[str]:
    """줄 앞의 목록 기호(-)와 제목 기호(#)를 떼고 문장으로 나눈다. 1.2kg 같은 소수점에서는 나누지 않는다."""
    text = re.sub(r"^\s*(-|#+)\s+", "", text, flags=re.MULTILINE)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def chunk_sentences(chunk: dict, product: dict) -> list[str]:
    """조각에서 머리말을 빼고 문장으로 나눈다."""
    return split_sentences(chunk["body"].removeprefix(product["header"]))


def page_sentences(product: dict) -> list[str]:
    """조각에 꼭 들어가야 할 원문 문장. 제목, 상품 정보 줄, 배송과 교환 구역은 뺀다."""
    sentences = []
    for part in product["page"].split("\n## ")[1:]:
        title, text = part.split("\n", 1)
        if title.strip() != "배송과 교환":
            sentences += split_sentences(text)
    return sentences


def not_in(sentences: list[str], others: list[str]) -> list[str]:
    """others에 똑같은 문장이 없는 문장만 고른다."""
    known = {squeeze(s) for s in others}
    return [s for s in sentences if squeeze(s) not in known]


def find_changed(chunks: list[dict], by_id: dict) -> list[str]:
    """조각의 문장 중 원문에 없는 문장을 찾는다. 머리말뿐인 조각도 알린다."""
    found = []
    for c in chunks:
        product = by_id[c["product_id"]]
        sentences = chunk_sentences(c, product)
        wrong = not_in(sentences, split_sentences(product["page"])) if sentences else ["(머리말뿐인 조각)"]
        found += [f"{product['id']} {s}" for s in wrong]
    return found


def find_missing(chunks: list[dict], products: list[dict]) -> list[str]:
    """원문 문장 중 그 상품의 어느 조각에도 없는 문장을 상품 순서로 찾는다."""
    found = []
    for p in products:
        used = [s for c in chunks if c["product_id"] == p["id"] for s in chunk_sentences(c, p)]
        found += [f"{p['id']} {s}" for s in not_in(page_sentences(p), used)]
    return found


def report(title: str, items: list[str]) -> None:
    """검사 하나의 결과를 출력한다."""
    print(f"- {title}: {len(items)}개")
    for item in items:
        print(f"    {item}")


def check(chunks: list[dict], products: list[dict]) -> None:
    """조각이 없는 상품, 너무 긴 조각, 원문에 없는 문장, 조각에 빠진 문장을 출력한다."""
    by_id = {p["id"]: p for p in products}
    have = {c["product_id"] for c in chunks}
    print(f"\n[검사] 상품 {len(products)}개, 조각 {len(chunks)}개")
    report("조각이 없는 상품", [i for i in by_id if i not in have])
    report(
        f"{MAX_LEN}자를 넘는 조각",
        [f"{c['product_id']} ({len(c['body'])}자) {c['body'][:60]}" for c in chunks if len(c["body"]) > MAX_LEN],
    )
    report("원문에 없는 문장", find_changed(chunks, by_id))
    report("조각에 빠진 원문 문장", find_missing(chunks, products))


def main() -> None:
    products = load_products()
    if OUT.exists():
        print(f"{OUT.name}이 이미 있어 LLM을 부르지 않습니다. 다시 자르려면 파일을 지우세요.")
        chunks = json.loads(OUT.read_text(encoding="utf-8"))
    else:
        chunks = make_chunks(products)
        if not chunks:
            raise SystemExit("모든 묶음이 실패해 저장하지 않았습니다.")
        OUT.write_text(json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{OUT.name}에 저장했습니다.")
    check(chunks, products)


if __name__ == "__main__":
    main()
