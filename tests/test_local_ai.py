import io
import json
import unittest
from unittest.mock import Mock, patch

from pypdf import PdfWriter

from polarops.agent.evaluate import evaluate
from polarops.agent.graph import prompt
from polarops.agent.llm import LLMError, OfflineDemo, Ollama, provider
from polarops.config import AppSettings
from polarops.documents.parsers import _pdf


class LocalFeatures(unittest.TestCase):
    def test_provider_uses_loopback_and_schema(self):
        model = provider(AppSettings(ollama_model="local-test"))
        self.assertIsInstance(model, Ollama)
        with patch("httpx.Client") as client:
            post = client.return_value.__enter__.return_value.post
            post.return_value.json.return_value = {"response": '{"answered": true}'}
            schema = {"type": "object"}
            self.assertEqual(model.generate("system", "input", schema), {"answered": True})
            self.assertEqual(post.call_args.args, ("http://127.0.0.1:11434/api/generate",))
            self.assertEqual(post.call_args.kwargs["json"]["format"], schema)
            self.assertFalse(client.call_args.kwargs["trust_env"])
            post.return_value.json.return_value = {"response": "broken"}
            with self.assertRaises(LLMError):
                model.generate("system", "input", schema)

    def test_prompt_comparison_exercises_both_versions(self):
        model = Mock(wraps=OfflineDemo())
        for version in (1, 2):
            self.assertTrue(all(evaluate(model, version).values()))
            system = model.generate.call_args_list[-6].args[0]
            self.assertIn(prompt("intent", version=version), system)
        self.assertNotEqual(prompt("intent", version=1), prompt("intent", version=2))

    def test_clarification_lists_known_candidates(self):
        inputs = {
            "question": "Kal wali gaadi?",
            "results_so_far": [],
            "earlier_turns": [{"answer": "SHP-0001 and SHP-0002"}],
        }
        reply = OfflineDemo().generate("", json.dumps(inputs), {"properties": {"tool_calls": {}}})
        self.assertEqual(reply["tool_calls"], [])
        for identifier in ("SHP-0001", "SHP-0002"):
            self.assertIn(identifier, reply["clarification"])

    def test_ocr_keeps_original_page_number(self):
        writer = PdfWriter()
        for _ in range(2):
            writer.add_blank_page(width=200, height=200)
        data = io.BytesIO()
        writer.write(data)
        with patch("polarops.documents.parsers._ocr_page", side_effect=["", "Keep chilled"]):
            blocks, warnings = _pdf(data.getvalue())
        self.assertEqual([(b.text, b.page) for b in blocks], [("Keep chilled", 2)])
        self.assertIn("page 2: text recognized by OCR", warnings)
