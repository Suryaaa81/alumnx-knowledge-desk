import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import MODEL, TALENT_HUNT_BASE, UNKNOWN, answer_question, load_passages, parse_passages, request_json
from storage import Store


class KnowledgeChatTests(unittest.TestCase):
    def test_cloud_markdown_uses_same_chunking_as_local_export(self):
        text = "# Example program\nPython Atlas classes run on Saturdays."
        self.assertEqual(parse_passages(text), self.passages)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        source = self.root / "source.md"
        source.write_text("# Example program\nPython Atlas classes run on Saturdays.", encoding="utf-8")
        self.passages = load_passages(source)
        self.db = self.root / "chat.sqlite3"

    def test_follow_up_cites_source_and_tracks_billable_thinking(self):
        response = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"claims": [
                {"text": "Classes run on Saturdays.", "source": 1,
                 "quote": "classes run on Saturdays."},
                {"text": "It is free.", "source": 1, "quote": "Tuition is free."},
            ]})}]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20,
                              "thoughtsTokenCount": 10},
        }
        prior = [{"question": "Tell me about Python Atlas", "answer": "It's a program."}]
        with patch("agent.generate", return_value=response), patch.dict(
            "os.environ", {"GEMINI_INPUT_USD_PER_M": "0.25", "GEMINI_OUTPUT_USD_PER_M": "1.50"}
        ):
            answer, sources, usage = answer_question("When is it?", prior, self.passages, "fake")
        self.assertEqual(answer, "Classes run on Saturdays. [1]")
        self.assertEqual(sources[0]["section"], "Example program")
        self.assertEqual(usage[1]["Thinking"], 10)
        self.assertAlmostEqual(usage[1]["USD"], 0.00007)
        conversation = Store(self.db).save("one", None, "When is it?", answer, sources, usage)
        self.assertEqual(Store(self.db).turns("one", conversation)[0]["usage"], usage)
        self.assertEqual(Store(self.db).turns("two", conversation), [])
        with self.assertRaises(PermissionError):
            Store(self.db).save("two", conversation, "Other", answer, sources, usage)

    def test_no_matching_evidence_skips_paid_call(self):
        with patch("agent.generate") as generate:
            answer, sources, usage = answer_question("Neptune atmosphere?", [], self.passages, "fake")
        self.assertEqual((answer, sources), (UNKNOWN, []))
        self.assertEqual(usage[0]["USD"], 0)
        generate.assert_not_called()

    def test_credit_key_routes_to_alumnx_gateway(self):
        with patch.dict("os.environ", {"GEMINI_FDE_TALENT_HUNT_KEY": "synthetic-credit-key",
                                       "ALUMNX_ISOLATE_MODEL_HTTP": ""}), \
                patch("agent.urlopen", return_value=io.BytesIO(b"{}")) as send:
            request_json("synthetic-credit-key", MODEL, "Test instruction", {"question": "Hello"})
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, f"{TALENT_HUNT_BASE}/v1beta/models/{MODEL}:generateContent")
        self.assertEqual(request.get_header("X-goog-api-key"), "synthetic-credit-key")
        self.assertEqual(json.loads(request.data)["generationConfig"]["responseMimeType"], "application/json")

    def test_worker_access_violation_is_a_failed_stage(self):
        failure = type("WorkerResult", (), {"returncode": 0xC0000005})()
        with patch.dict("os.environ", {"ALUMNX_ISOLATE_MODEL_HTTP": "1"}), \
                patch("agent.subprocess.run", return_value=failure) as worker:
            answer, sources, usage = answer_question("Python Atlas classes?", [], self.passages, "fixture-key")
        worker.assert_called_once()
        self.assertNotIn("fixture-key", " ".join(worker.call_args.args[0]))
        self.assertIn("unavailable", answer)
        self.assertEqual(sources, [])
        self.assertEqual(usage[-1]["Status"], "Unavailable")
        self.assertIsNone(usage[-1]["USD"])


if __name__ == "__main__":
    unittest.main()
