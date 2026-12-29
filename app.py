"""상품 검색 챗봇 웹사이트.

실행: python -X utf8 -m streamlit run app.py
(Windows에서 -X utf8 이 없으면 llm.py가 LLM의 한글 답을 읽지 못한다)

왼쪽에서 검색 방식을 고르고 질문을 쓰면 AI 답과 참고한 상품을 보여 준다.
"""

import csv
import traceback
from pathlib import Path

import streamlit as st

from answer import answer

ROOT = Path(__file__).resolve().parent

# 화면에 보여 줄 검색 방식 이름. 여기에 없는 파일은 파일 이름이 그대로 나온다.
SEARCH_LABELS = {
    "random_baseline": "무작위 (비교용)",
    "keyword": "글자로 찾기 (미션 2)",
    "vector": "뜻으로 찾기 (미션 3)",
    "my_best_qwen": "개선한 검색 (미션 4)",
}
HIDDEN = {"__init__", "my_best", "vector_qwen"}  # 목록에 보여 주지 않을 파일

with open(ROOT / "data" / "products.csv", encoding="utf-8") as f:
    PRODUCTS = {row["id"]: row for row in csv.DictReader(f)}


def show_products(product_ids: list[str]) -> None:
    """찾은 상품을 카드로 나란히 보여 준다."""
    if not product_ids:
        st.write("조건에 맞는 상품을 찾지 못했습니다. 다른 말로 물어보세요.")
        return
    for column, pid in zip(st.columns(len(product_ids)), product_ids):
        product = PRODUCTS[pid]
        with column.container(border=True):
            st.caption(f"{pid} · {product['category']}")
            st.markdown(f"**{product['name']}**")
            st.write(f"{int(product['price']):,}원")


st.set_page_config(page_title="상품 검색 챗봇", page_icon="🛍️")
st.title("🛍️ 상품 검색 챗봇")

names = sorted(p.stem for p in (ROOT / "search").glob("*.py") if p.stem not in HIDDEN)
search_name = st.sidebar.selectbox("검색 방식", names, format_func=lambda n: SEARCH_LABELS.get(n, n))

question = st.text_input("무엇을 찾으세요?", placeholder="예: 여름에 입기 시원한 바지")

if question:
    st.subheader("AI 답변")
    try:
        with st.spinner("상품을 찾아 답을 쓰고 있습니다..."):
            text, found = answer(search_name, question)
    except Exception:
        traceback.print_exc()  # 자세한 오류는 터미널에만 남긴다
        st.error("답을 만들지 못했습니다. 잠시 뒤 다시 시도하세요. 계속 안 되면 터미널의 오류를 확인하세요.")
        st.stop()
    st.write(text.replace("~", "\\~"))  # 7~8월의 ~ 가 취소선으로 바뀌지 않게 한다

    st.subheader("참고한 상품")
    show_products(found)
