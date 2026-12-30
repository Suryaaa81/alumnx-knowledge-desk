import hashlib
import os
import secrets
from pathlib import Path

import streamlit as st

from agent import MODEL, answer_question, load_passages, parse_passages
from analytics import RATINGS, infer_sentiment, question_category, summarize, usage_totals
from jobs import job_answer, keyword_query
from storage import Store

ROOT = Path(__file__).resolve().parent
KB_URL = "https://docs.google.com/document/d/12lz4L7rbOod86ouZ_ir5pd_uwySbnuw6uUKwNaZcd84/edit"

st.set_page_config(page_title="Alumnx Knowledge Desk", page_icon="💬", layout="centered")
st.html("""
<style>
[data-testid="stChatMessage"] {
    border: 1px solid #dce8e2;
    border-radius: 18px 18px 18px 5px;
    background: #f1f7f4;
    margin: .45rem 8% .45rem 0;
    width: auto;
}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    border-radius: 18px 18px 5px 18px;
    background: #e2f0e8;
    margin: .45rem 0 .45rem 14%;
}
[data-testid="stChatMessage"] [data-testid="stText"] {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
""")

access_code = os.getenv("APP_ACCESS_CODE")
preview = os.getenv("ALUMNX_LOCAL_PREVIEW") == "1"
requires_access = os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("ALUMNX_REQUIRE_ACCESS_CODE") == "1"
if requires_access and not access_code:
    st.error("Reviewer access is not configured.")
    st.stop()
if access_code and not st.session_state.get("access_granted"):
    st.title("Alumnx Knowledge Desk")
    with st.form("access"):
        entered = st.text_input("Demo access code", type="password")
        if st.form_submit_button("Open demo"):
            if secrets.compare_digest(entered.encode(), access_code.encode()):
                st.session_state.access_granted = True
                st.rerun()
            st.error("Check the access code and try again.")
    st.stop()

store = Store(os.getenv("CHAT_DB_PATH", str(ROOT / "data" / "chat.sqlite3")))
if "workspace" not in st.session_state:
    st.session_state.workspace = secrets.token_urlsafe(32)
    st.session_state.active = None

with st.sidebar:
    st.header("Conversations")
    if st.button("New conversation", width="stretch"):
        st.session_state.active = None
        st.rerun()
    with st.expander("Save or restore workspace"):
        st.caption("Keep this private key to reopen your conversations after closing the app.")
        st.code(st.session_state.workspace)
        with st.form("restore", clear_on_submit=True):
            restored = st.text_input("Workspace key", type="password")
            if st.form_submit_button("Restore"):
                key = restored.strip()
                owner = hashlib.sha256(key.encode()).hexdigest()
                if len(key) == 43 and store.conversations(owner):
                    st.session_state.workspace = key
                    st.session_state.active = store.conversations(owner)[0]["id"]
                    st.rerun()
                st.error("No saved conversations found for this key.")

owner = hashlib.sha256(st.session_state.workspace.encode()).hexdigest()
for chat in store.conversations(owner):
    if st.sidebar.button(chat["title"], key=chat["id"], width="stretch",
                         type="primary" if chat["id"] == st.session_state.active else "secondary"):
        st.session_state.active = chat["id"]
        st.rerun()

st.title("Alumnx Knowledge Desk")
st.caption("Ask about Alumnx programs or find jobs with a résumé.")
chat_tab, usage_tab, dashboard_tab = st.tabs(["Chat", "Conversation usage", "Dashboard"])
history = store.turns(owner, st.session_state.active)

with usage_tab:
    stages = [{"Query": index, **entry} for index, turn in enumerate(history, 1)
              for entry in turn["usage"]]
    if stages:
        totals = usage_totals(history)
        tokens_col, cost_col = st.columns(2)
        tokens_col.metric("Recorded tokens", f"{totals['tokens']:,}")
        cost_col.metric("Estimated USD", f"${totals['usd']:.6f}")
        if totals["partial"]:
            st.caption("Partial estimate. Some stages have unavailable usage or pricing.")
        st.dataframe(stages, hide_index=True, width="stretch",
                     column_config={"USD": st.column_config.NumberColumn(format="$%.6f")})
    else:
        st.caption("Usage will appear here after your first question.")

with dashboard_tab:
    conversations = [(chat["title"], store.turns(owner, chat["id"])) for chat in store.conversations(owner)]
    if conversations:
        categories, feedback, ai, rows = summarize(conversations)
        st.subheader("Question types")
        st.bar_chart([{"Type": category, "Questions": count} for category, count in categories.items()],
                     x="Type", y="Questions")
        human_col, ai_col = st.columns(2)
        with human_col:
            st.subheader("Human feedback")
            st.table([{"Rating": rating, "Responses": feedback[rating]} for rating in RATINGS])
        with ai_col:
            st.subheader("AI-inferred sentiment")
            st.caption("Conversations without a human rating.")
            st.table([{"Sentiment": rating, "Conversations": ai[rating]} for rating in RATINGS])
        st.subheader("Conversation analytics")
        total = usage_totals([turn for _, turns in conversations for turn in turns])
        token_col, cost_col = st.columns(2)
        token_col.metric("Workspace recorded tokens", f"{total['tokens']:,}")
        cost_col.metric("Workspace estimated USD", f"${total['usd']:.6f}")
        st.dataframe(rows, hide_index=True, width="stretch",
                     column_config={"Estimated USD": st.column_config.NumberColumn(format="$%.6f")})
    else:
        st.caption("Start a conversation to see question types, feedback, sentiment and costs.")

with chat_tab:
    for turn in history:
        with st.chat_message("user"):
            st.text(turn["question"])
        with st.chat_message("assistant"):
            for paragraph in turn["answer"].split("\n\n"):
                st.text(paragraph)
            for job in turn["jobs"]:
                with st.container(border=True):
                    st.text(job["title"])
                    st.caption(job["reason"])
                    st.link_button("View job on portal", job["url"])
            if turn["sources"]:
                with st.expander("View supporting excerpts"):
                    for index, source in enumerate(turn["sources"], 1):
                        st.text(f"[{index}] {source['section']}")
                        st.text(source["quote"])
                    st.link_button("Open Alumnx Knowledge Base", KB_URL)
            with st.expander("Query usage"):
                query = usage_totals([turn])
                prefix = "Partial estimate" if query["partial"] else "Estimated cost"
                st.caption(f"{query['tokens']:,} recorded tokens · {prefix} ${query['usd']:.6f}")
                st.dataframe(turn["usage"], hide_index=True, width="stretch",
                             column_config={"USD": st.column_config.NumberColumn(format="$%.6f")})
            st.caption(f"Your rating: {turn['feedback']}" if turn["feedback"] else "How was this response?")
            for column, rating in zip(st.columns(3), RATINGS):
                if column.button(rating, key=f"rating-{turn['id']}-{rating}",
                                 type="primary" if turn["feedback"] == rating else "secondary"):
                    store.rate(owner, turn["id"], rating)
                    st.rerun()
    try:
        cloud_knowledge = os.getenv("ALUMNX_KB_MARKDOWN")
        passages = (parse_passages(cloud_knowledge) if cloud_knowledge
                    else load_passages(os.getenv("ALUMNX_KB_PATH", str(ROOT / "data" / "knowledge.md"))))
    except (UnicodeError, OSError):
        passages = []
    credit_key = None if preview else os.getenv("GEMINI_FDE_TALENT_HUNT_KEY")
    api_key = None if preview else credit_key or os.getenv("GEMINI_API_KEY")
    mcp_url = None if preview else os.getenv("ALUMNX_MCP_URL")
    model = os.getenv("GEMINI_MODEL", MODEL)
    if not passages:
        st.info("Add the official Alumnx Knowledge Base export to enable chat.")
    if preview:
        st.info("Local preview. Chat and job search are disabled. Restart without -Preview for a live test.")
    elif not api_key:
        st.info("Configure your Gemini credit key to enable Alumnx answers, résumé analysis and sentiment.")
    if credit_key:
        st.caption("The Alumnx gateway logs model requests and replies. Use made-up résumés and keep personal or confidential details out of chat.")
    if not preview and not mcp_url:
        st.caption("Job search requires the personal Alumnx MCP link on the server.")
    st.caption("Attach a text-based PDF or DOCX (up to 5 MB), or type /jobs followed by a keyword.")
    message = st.chat_input("Ask about Alumnx or find jobs", max_chars=1200,
                            accept_file=True, file_type=["pdf", "docx"],
                            disabled=not ((passages and api_key) or mcp_url))
    if message and (message.text.strip() or message.files):
        question = message.text.strip()
        upload = message.files[0] if message.files else None
        job_list, sources, usage = [], [], []
        sentiment = None
        with st.spinner("Checking sources and tools…"):
            if upload:
                question = "Find jobs based on my résumé"
                category = "Résumé job matching"
                if api_key and mcp_url:
                    job_list_input = (upload.name, upload.getvalue())
                    answer, job_list, usage = job_answer(question, job_list_input, api_key, model, mcp_url)
                else:
                    answer = "Résumé matching requires Gemini and a configured Alumnx Jobs connection."
            elif keyword_query(question) is not None:
                category = "Keyword job search"
                answer, job_list, usage = job_answer(question, None, api_key, model, mcp_url)
            else:
                category = question_category(question, history)
                if passages and api_key:
                    answer, sources, usage = answer_question(question, history, passages, api_key, model)
                else:
                    answer = "Alumnx answers require the official Knowledge Base and a configured Gemini key."
            model_failed = any(item["Status"] == "Unavailable" and item["Model"] != "Local"
                               or item["Status"].startswith("API error") for item in usage)
            if api_key and not model_failed and not any(turn["feedback"] for turn in history):
                sentiment, entry = infer_sentiment(api_key, model, question, answer, history)
                usage.append(entry)
            st.session_state.active = store.save(
                owner, st.session_state.active, question, answer, sources, usage,
                category=category, jobs=job_list, sentiment=sentiment,
            )
        st.rerun()
