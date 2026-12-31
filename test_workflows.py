import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from streamlit.testing.v1 import AppTest

from agent import stage
from jobs import JobsUnavailable, keyword_query, rank_jobs, read_job_result, resume_text, search_jobs, tool_arguments
from storage import Store


RESUME = "Fictional candidate. Python, FastAPI and PostgreSQL. Contact: example@example.test."
PORTAL = [
    {"title": "Senior Java Engineer", "url": "https://example.test/job/java", "description": "Java and Spring."},
    {"title": "Junior Python Engineer", "url": "https://example.test/job/python", "description": "FastAPI and PostgreSQL."},
    {"title": "Duplicate", "url": "https://example.test/job/python"},
    {"title": "Unsafe link", "url": "javascript:alert(1)"},
]
COUNTS = {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 10}
MODEL = "gemini-3.1-flash-lite"


def fixture_docx():
    document = Document()
    document.add_paragraph(RESUME)
    data = io.BytesIO()
    document.save(data)
    return data.getvalue()


def fixture_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=400, height=300)
    name = NameObject
    font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                             name("/BaseFont"): name("/Helvetica")})
    page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(f"BT /F1 10 Tf 10 250 Td ({RESUME}) Tj ET".encode())
    page.replace_contents(content)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


class JobsTests(unittest.TestCase):
    def test_tool_result_accepts_fenced_json_and_rejects_unstructured_text(self):
        def result(text):
            return SimpleNamespace(structuredContent=None, content=[SimpleNamespace(type="text", text=text)])
        self.assertEqual(read_job_result(result("```json\n" + json.dumps(PORTAL) + "\n```")), PORTAL)
        with self.assertRaisesRegex(JobsUnavailable, "unrecognized result"):
            read_job_result(result("A message without data"))
        with self.assertRaisesRegex(JobsUnavailable, "possible authorization error") as error:
            read_job_result(result("Unauthorized: private-provider-value"))
        self.assertNotIn("private-provider-value", str(error.exception))

    def test_portal_text_job_cards_preserve_links(self):
        text = (
            "## Search results\n"
            "1. **Junior Python Engineer**\nSkills: Python and PostgreSQL\n"
            "[View job](https://example.test/jobs/python)\n\n"
            "**Job Title:** Senior Java Engineer\n"
            "Job URL: /jobs/java\n"
        )
        response = SimpleNamespace(structuredContent=None,
                                   content=[SimpleNamespace(type="text", text=text)])
        cards = rank_jobs(read_job_result(response), ["Python"], "junior")
        self.assertEqual([job["url"] for job in cards],
                         ["https://example.test/jobs/python", "https://alumnx.com/jobs/java"])

    def test_pdf_and_docx_extract_and_redact(self):
        for name, payload in (("mock.pdf", fixture_pdf()), ("mock.docx", fixture_docx())):
            with self.subTest(name=name):
                text = resume_text(name, payload)
                self.assertIn("FastAPI", text)
                self.assertNotIn("example@example.test", text)
        with self.assertRaises(ValueError):
            resume_text("broken.pdf", b"invalid")

    def test_schema_discovery_and_search_only_mcp(self):
        tool = "search_jobs_by_resume"
        schema = {"properties": {"resume_text": {"type": "string"}}, "required": ["resume_text"]}
        self.assertEqual(tool_arguments(tool, schema, "Python"), {"resume_text": "Python"})
        session = SimpleNamespace(
            initialize=AsyncMock(),
            list_tools=AsyncMock(return_value=SimpleNamespace(tools=[
                SimpleNamespace(name=tool, inputSchema=schema), SimpleNamespace(name="post_job"),
            ])),
            call_tool=AsyncMock(return_value=SimpleNamespace(
                isError=False, structuredContent=None,
                content=[SimpleNamespace(type="text", text=json.dumps({"jobs": PORTAL}))],
            )),
        )

        @asynccontextmanager
        async def client(*args, **kwargs):
            yield session

        @asynccontextmanager
        async def transport(*args, **kwargs):
            yield None, None, None

        with patch("mcp.ClientSession", client), patch("mcp.client.streamable_http.streamable_http_client", transport):
            self.assertEqual(search_jobs("https://example.test/mcp", tool, "Python"), PORTAL)
            session.call_tool.assert_awaited_once_with(tool, {"resume_text": "Python"})
            with self.assertRaises(JobsUnavailable):
                search_jobs("https://example.test/mcp", "post_job", "never")
            self.assertEqual(session.call_tool.await_count, 1)
        self.assertEqual(keyword_query("/jobs Python"), "Python")
        self.assertEqual(keyword_query("Find Python jobs"), "Python jobs")
        self.assertIsNone(keyword_query("Does the program guarantee jobs?"))


class AppWorkflowTests(unittest.TestCase):
    def test_upload_job_cards_feedback_and_dashboard(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "chat.sqlite3"
            source = Path(folder) / "knowledge.md"
            source.write_text("# Example\nThe test program runs on Saturdays.", encoding="utf-8")
            settings = {"CHAT_DB_PATH": str(db), "GEMINI_API_KEY": "mock", "GEMINI_FDE_TALENT_HUNT_KEY": "",
                        "ALUMNX_KB_PATH": str(source), "ALUMNX_MCP_URL": "https://example.test/mcp",
                        "APP_ACCESS_CODE": "legacy-fixture-code", "ALUMNX_REQUIRE_ACCESS_CODE": "1",
                        "GEMINI_MODEL": MODEL,
                        "GEMINI_INPUT_USD_PER_M": "0.25", "GEMINI_OUTPUT_USD_PER_M": "1.50"}
            with patch.dict(os.environ, settings), patch("jobs.analyze_json") as profile, \
                    patch("jobs.search_jobs", return_value=PORTAL) as portal, \
                    patch("analytics.analyze_json") as sentiment, patch("agent.generate") as generate:
                profile.return_value = ({"skills": ["Python", "FastAPI", "PostgreSQL"], "seniority": "junior"},
                                        stage("Résumé analysis", MODEL, metadata=COUNTS))
                sentiment.return_value = ({"sentiment": "Neutral"},
                                          stage("Sentiment analysis", MODEL, metadata=COUNTS))
                generate.return_value = {"usageMetadata": COUNTS, "candidates": [{"content": {"parts": [
                    {"text": json.dumps({"claims": [{"text": "The program runs on Saturdays.",
                                                    "source": 1, "quote": "runs on Saturdays."}]})}
                ]}}]}
                script = str(Path(__file__).with_name("app.py"))
                app = AppTest.from_file(script, default_timeout=30).run()
                self.assertFalse(app.code)
                self.assertFalse(app.get("download_button"))
                next(button for button in app.button if button.label == "Prepare recovery file").click().run()
                self.assertFalse(app.code)
                self.assertEqual(len(app.get("download_button")), 1)
                app.chat_input[0].upload("made-up.docx", fixture_docx()).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.chat_message[1].text[1].value, "Junior Python Engineer")
                self.assertIn("https://example.test/job/python", [item.proto.url for item in app.get("link_button")])
                self.assertEqual(json.loads(portal.call_args.args[2])["skills"][0], "Python")
                self.assertNotIn("example@example.test", profile.call_args.args[4]["resume"])

                owner = hashlib.sha256(app.session_state.workspace.encode()).hexdigest()
                store = Store(db)
                first = store.conversations(owner)[0]["id"]
                turn = store.turns(owner, first)[0]
                self.assertEqual([job["title"] for job in turn["jobs"]], ["Junior Python Engineer", "Senior Java Engineer"])
                self.assertEqual(turn["sentiment"], "Neutral")
                self.assertIsNone(turn["feedback"])
                next(button for button in app.button if button.label == "Happy").click().run()
                self.assertEqual(store.turns(owner, first)[0]["feedback"], "Happy")
                with self.assertRaises(PermissionError):
                    store.rate("someone else", turn["id"], "Not happy")
                app.chat_input[0].upload("made-up.pdf", fixture_pdf(), "application/pdf").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(store.turns(owner, first)), 2)
                self.assertEqual(portal.call_args.args[1], "search_jobs_by_resume")
                app.chat_input[0].set_value("/jobs Python Engineer").run()
                self.assertFalse(app.exception)
                self.assertEqual(portal.call_args.args[1:], ("search_jobs_by_keyword", "Python Engineer"))

                next(button for button in app.button if button.label == "New conversation").click().run()
                app.chat_input[0].set_value("Tell me about the test program").run()
                restored = AppTest.from_file(script, default_timeout=30).run()
                restored.text_input[0].set_value(app.session_state.workspace)
                next(button for button in restored.button if button.label == "Restore").click().run()
                restored.chat_input[0].set_value("When is it?").run()
                self.assertFalse(restored.exception)
                self.assertEqual(generate.call_args.args[3][0]["question"], "Tell me about the test program")
                self.assertEqual(len(restored.chat_message), 4)

                dashboard = next(frame.value for frame in restored.dataframe if "Source" in frame.value.columns)
                self.assertEqual(set(dashboard["Source"]), {"AI inferred", "Human provided (latest rating)"})
                chat_row = dashboard.loc[dashboard["Source"] == "AI inferred"].iloc[0]
                self.assertEqual(chat_row["Recorded tokens"], 520)
                self.assertAlmostEqual(chat_row["Estimated USD"], 0.00028)
                self.assertTrue(any("260 recorded tokens" in caption.value and "$0.000140" in caption.value
                                    for caption in restored.caption))
                details = next(frame.value for frame in restored.dataframe if "Query" in frame.value.columns)
                self.assertEqual(set(details["Stage"]), {"Knowledge retrieval", "Answer generation", "Sentiment analysis"})
                self.assertEqual(set(details["Query"]), {1, 2})


if __name__ == "__main__":
    unittest.main()
