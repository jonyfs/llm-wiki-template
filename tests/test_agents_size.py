"""AGENTS.md is loaded into every agent session, so it must stay small (CONTRIBUTING.md: under 8 KB)."""
from __future__ import annotations

import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 8192


class AgentsSizeTests(unittest.TestCase):
    def test_agents_md_is_at_most_8_kb(self) -> None:
        size = (REPO_ROOT / "AGENTS.md").stat().st_size
        self.assertLessEqual(size, MAX_BYTES, f"AGENTS.md is {size} bytes; move detail into a skill or its references/ folder")


if __name__ == "__main__":
    unittest.main()
