"""Chat interface: ask a business question in plain English, get an answer, a table, a chart, the SQL.

Run with:  streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import streamlit as st

from nl2sql.service import AnalyticsService, Answer, missing_api_key
from nl2sql.viz import build_figure

EXAMPLES = [
    "What are the top 5 products by revenue?",
    "How did monthly revenue change in 2004?",
    "Which countries have the most customers?",
    "How many orders were cancelled in 2004?",
    "Which product lines have the highest profit margin?",
]
HISTORY_TURNS = 4  # earlier question/answer pairs sent to the model for follow-ups

st.set_page_config(page_title="Ask your data", layout="wide")


@st.cache_resource(show_spinner=False)
def get_service() -> AnalyticsService:
    return AnalyticsService()


def render_answer(answer: Answer, key: str, show_sql: bool) -> None:
    if answer.status == "answered":
        st.markdown(answer.message)
    elif answer.status == "needs_clarification":
        st.info(answer.message)
    elif answer.status == "cannot_answer":
        st.warning(answer.message)
    else:
        st.error(answer.message)

    if answer.result is not None:
        frame = answer.result.to_dataframe()
        st.dataframe(frame, hide_index=True, width="stretch")
        if answer.result.truncated:
            st.caption(f"Showing the first {answer.result.row_count} rows (row limit reached).")
        if answer.chart is not None:
            st.plotly_chart(
                build_figure(answer.chart, answer.result), width="stretch", key=f"chart-{key}"
            )
        st.download_button(
            "Download CSV", frame.to_csv(index=False), "result.csv", "text/csv", key=f"csv-{key}"
        )
    if show_sql and answer.sql:
        with st.expander("SQL"):
            st.code(answer.sql, language="sql")
    if answer.attempts or answer.latency_s:
        with st.expander("Details"):
            for attempt in answer.attempts:
                if attempt.outcome != "executed":
                    st.caption(f"Attempt {attempt.outcome}: {attempt.detail}")
            st.caption(
                f"{answer.latency_s:.1f}s | {answer.requests} model calls | "
                f"{answer.input_tokens} in / {answer.output_tokens} out tokens | {answer.model}"
            )


def history_for_model(messages: list[dict]) -> list[dict[str, str]]:
    turns: list[dict[str, str]] = []
    for message in messages[-2 * HISTORY_TURNS :]:
        turns.append(
            {"role": "user", "content": message["content"]}
            if message["role"] == "user"
            else message["answer"].history_turn()
        )
    return turns


service = get_service()
try:
    reference_date = service.reference_date()
except Exception as exc:  # the UI boundary: show how to fix it instead of a traceback
    st.error(f"Cannot reach the database ({type(exc).__name__}). Start it and load the data:")
    st.code("docker compose up -d\nnl2sql data load", language="bash")
    st.stop()

if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    st.header("Ask your data")
    st.caption(
        f"Retail sales database. Relative dates such as 'last quarter' count back from {reference_date:%B %d, %Y}."
    )
    show_sql = st.toggle("Show SQL", value=True)
    st.subheader("Try asking")
    for i, example in enumerate(EXAMPLES):
        if st.button(example, key=f"example-{i}", width="stretch"):
            st.session_state.queued = example
    if st.button("Clear conversation", width="stretch"):
        st.session_state.messages = []
        st.rerun()
    st.divider()
    st.caption(f"Model: {service.model_name}")
    st.caption(
        "Read-only access. Personal contact details, credit limits and payment records are not available."
    )

st.title("Ask your data")
if missing_api_key():
    st.warning("OPENAI_API_KEY is not set. Add it to .env and restart the app.")

for i, message in enumerate(st.session_state.messages):
    with st.chat_message(message["role"]):
        if message["role"] == "user":
            st.markdown(message["content"])
        else:
            render_answer(message["answer"], str(i), show_sql)

question = st.session_state.pop("queued", None) or st.chat_input(
    "Ask a question about sales, products or customers", disabled=missing_api_key()
)
if question:
    history = history_for_model(st.session_state.messages)
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"), st.spinner("Working on it..."):
        answer = service.ask(question, history)
        render_answer(answer, str(len(st.session_state.messages)), show_sql)
    st.session_state.messages.append(
        {"role": "assistant", "content": answer.message, "answer": answer}
    )
