from __future__ import annotations

import unittest
from pathlib import Path


WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "daily.yml"


class WorkflowTests(unittest.TestCase):
    def test_workflow_contract(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn('cron: "7 0 * * *"', text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("permissions:\n  contents: write", text)
        self.assertIn("PUSH_ENABLED: ${{ vars.PUSH_ENABLED }}", text)
        self.assertIn("state/sent.json", text)
        self.assertIn("state/last_run.json", text)
        self.assertIn("if: always()", text)
        self.assertNotRegex(text, r"(?m)^\s{4}if:.*PUSH_ENABLED")
        # The script, not the workflow, decides whether to run the pipeline.
        self.assertIn("python -m pubmed_digest", text)
        self.assertIn("--dry-run", text)


if __name__ == "__main__":
    unittest.main()
