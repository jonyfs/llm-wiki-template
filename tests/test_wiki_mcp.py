from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "wiki_mcp.py"
EXAMPLE_ROOT = REPO_ROOT / "examples" / "populated-wiki"
MODERN_META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
    "io.modelcontextprotocol/clientInfo": {"name": "test-client", "version": "1.0.0"},
}


def request(request_id: object, method: str, params: dict | None = None) -> dict:
    message: dict[str, object] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        message["params"] = params
    return message


def call(request_id: int, name: str, arguments: dict | None = None) -> dict:
    return request(request_id, "tools/call", {"name": name, "arguments": arguments or {}})


def snapshot(root: Path) -> dict[str, tuple[int, int, str]]:
    state = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            path = Path(dirpath) / name
            stat = path.stat()
            state[path.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return state


class WikiMcpTests(unittest.TestCase):
    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="wiki-mcp-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        shutil.copytree(EXAMPLE_ROOT, root, dirs_exist_ok=True)
        return root

    def converse(self, root: Path, lines: list[object]) -> tuple[list[dict], str]:
        payload = "".join((line if isinstance(line, str) else json.dumps(line)) + "\n" for line in lines)
        process = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root)],
            input=payload.encode("utf-8"),
            capture_output=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(process.returncode, 0, msg=process.stderr.decode("utf-8", "replace"))
        responses = []
        for raw in process.stdout.decode("utf-8").splitlines():
            message = json.loads(raw)  # every stdout line must be one JSON-RPC message
            self.assertEqual(message.get("jsonrpc"), "2.0")
            responses.append(message)
        return responses, process.stderr.decode("utf-8", "replace")

    def by_id(self, responses: list[dict]) -> dict[object, dict]:
        return {response.get("id"): response for response in responses}

    def text_of(self, response: dict) -> str:
        content = response["result"]["content"]
        self.assertEqual(content[0]["type"], "text")
        return content[0]["text"]

    def test_legacy_initialize_handshake_echoes_supported_version(self) -> None:
        root = self.make_root()

        responses, _ = self.converse(root, [
            request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}),
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            request(2, "ping"),
            request(3, "initialize", {"protocolVersion": "1999-01-01", "capabilities": {}}),
        ])

        self.assertEqual(len(responses), 3, msg="notifications must not be answered")
        replies = self.by_id(responses)
        result = replies[1]["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.assertEqual(result["serverInfo"]["name"], "llm-wiki")
        self.assertIn("version", result["serverInfo"])
        self.assertEqual(replies[2]["result"], {})
        self.assertEqual(replies[3]["result"]["protocolVersion"], "2025-11-25")

    def test_modern_discover_and_unsupported_version(self) -> None:
        root = self.make_root()
        old_meta = dict(MODERN_META, **{"io.modelcontextprotocol/protocolVersion": "1900-01-01"})
        no_caps = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}

        replies = self.by_id(self.converse(root, [
            request(1, "server/discover", {"_meta": MODERN_META}),
            request(2, "tools/list", {"_meta": old_meta}),
            request(3, "tools/list", {"_meta": no_caps}),
            request(4, "tools/list", {"_meta": MODERN_META}),
            request(5, "tools/list", {"_meta": dict(MODERN_META, **{"io.modelcontextprotocol/protocolVersion": "2025-11-25"})}),
        ])[0])

        discover = replies[1]["result"]
        self.assertEqual(discover["resultType"], "complete")
        self.assertIn("2026-07-28", discover["supportedVersions"])
        self.assertEqual(discover["capabilities"], {"tools": {}})
        self.assertEqual(discover["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "llm-wiki")
        self.assertIn("ttlMs", discover)
        self.assertIn("cacheScope", discover)
        self.assertEqual(replies[2]["error"]["code"], -32022)
        self.assertEqual(replies[2]["error"]["data"]["requested"], "1900-01-01")
        self.assertIn("2026-07-28", replies[2]["error"]["data"]["supported"])
        self.assertEqual(replies[3]["error"]["code"], -32602)
        self.assertEqual(replies[4]["result"]["resultType"], "complete")
        self.assertEqual(len(replies[4]["result"]["tools"]), 6)
        # Every version advertised in `supported` must be accepted when the client retries with it.
        self.assertEqual(len(replies[5]["result"]["tools"]), 6)

    def test_tools_list_declares_read_only_tools_with_input_schemas(self) -> None:
        root = self.make_root()

        replies = self.by_id(self.converse(root, [request(1, "tools/list", {})])[0])

        tools = {tool["name"]: tool for tool in replies[1]["result"]["tools"]}
        self.assertEqual(set(tools), {"search", "read_page", "list_pages", "backlinks", "read_index", "recent_log"})
        for tool in tools.values():
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["annotations"]["readOnlyHint"])
        self.assertEqual(tools["search"]["inputSchema"]["required"], ["query"])

    def test_each_tool_returns_notebook_content(self) -> None:
        root = self.make_root()

        replies = self.by_id(self.converse(root, [
            call(1, "search", {"query": "spaced repetition", "limit": 3}),
            call(2, "search", {"query": "spaced", "type": "concept"}),
            call(3, "read_page", {"page": "example-concept"}),
            call(4, "read_page", {"page": "concepts/example-concept.md"}),
            call(5, "list_pages", {}),
            call(6, "list_pages", {"type": "source"}),
            call(7, "backlinks", {"slug": "example-concept"}),
            call(8, "read_index"),
            call(9, "recent_log", {"n": 2}),
            call(10, "search", {"query": "zzzzqqqq"}),
        ])[0])

        for request_id, reply in replies.items():
            self.assertFalse(reply["result"]["isError"], msg=(request_id, reply))
        self.assertLessEqual(len(self.text_of(replies[1]).splitlines()), 3)
        self.assertEqual(self.text_of(replies[2]).split(" ", 1)[0], "example-concept")
        page = (root / "wiki" / "concepts" / "example-concept.md").read_text(encoding="utf-8")
        self.assertEqual(self.text_of(replies[3]), page)
        self.assertEqual(self.text_of(replies[4]), page)
        listed = [line.split(" ", 1)[0] for line in self.text_of(replies[5]).splitlines()]
        self.assertEqual(listed, sorted(path.stem for path in (root / "wiki").rglob("*.md") if path.parent.name != "wiki"))
        self.assertEqual([line.split(" ", 2)[1] for line in self.text_of(replies[6]).splitlines()], ["[source]", "[source]"])
        self.assertIn("example-synthesis", self.text_of(replies[7]).splitlines())
        self.assertEqual(self.text_of(replies[8]), (root / "wiki" / "index.md").read_text(encoding="utf-8"))
        log_lines = self.text_of(replies[9]).splitlines()
        self.assertEqual(len(log_lines), 2)
        self.assertTrue(all(line.startswith("## [") for line in log_lines))
        self.assertEqual(self.text_of(replies[10]), "no matches")

    def test_traversal_and_bad_arguments_are_tool_errors(self) -> None:
        root = self.make_root()
        outside = root.parent / f"{root.name}-secret.md"
        outside.write_text("secret\n", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        (root / "wiki" / "concepts" / "link.md").symlink_to(outside)

        attempts = [
            "../AGENTS.md",
            "../../etc/passwd",
            "/etc/passwd",
            "concepts/../../raw/example-source-a.md",
            "concepts/link.md",
            "C:\\Windows\\win.ini",
            "missing-slug",
            ".index.json",
        ]
        lines = [call(index, "read_page", {"page": page}) for index, page in enumerate(attempts, start=1)]
        lines += [
            call(50, "search", {}),
            call(51, "search", {"query": "x", "limit": 0}),
            call(52, "list_pages", {"type": "nonsense"}),
            call(53, "backlinks", {"slug": "no-such-page"}),
            call(54, "read_page", {"page": "x", "extra": 1}),
        ]

        replies = self.by_id(self.converse(root, lines)[0])

        for request_id, reply in replies.items():
            self.assertTrue(reply["result"]["isError"], msg=(request_id, reply))
            self.assertNotIn("secret", self.text_of(reply))

    def test_unknown_method_unknown_tool_and_malformed_messages(self) -> None:
        root = self.make_root()

        responses, stderr = self.converse(root, [
            request(1, "resources/list", {}),
            request(2, "tools/call", {"name": "write_page", "arguments": {}}),
            "{not json",
            "[1, 2]",
            {"jsonrpc": "2.0", "method": "notifications/unknown"},
            request(3, "ping"),
        ])

        replies = self.by_id(responses)
        self.assertEqual(replies[1]["error"]["code"], -32601)
        self.assertEqual(replies[2]["error"]["code"], -32602)
        null_errors = sorted(response["error"]["code"] for response in responses if response.get("id") is None)
        self.assertEqual(null_errors, [-32700, -32600])
        self.assertEqual(replies[3]["result"], {})
        self.assertEqual(len(responses), 5)
        self.assertIn("wiki_mcp", stderr)

    def test_server_writes_no_file(self) -> None:
        root = self.make_root()
        before = snapshot(root)

        self.converse(root, [
            request(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}),
            call(2, "search", {"query": "memory"}),
            call(3, "list_pages"),
            call(4, "backlinks", {"slug": "example-entity"}),
            call(5, "read_page", {"page": "example-synthesis"}),
            call(6, "read_index"),
            call(7, "recent_log"),
            request(8, "tools/call", {"name": "search", "arguments": {"query": "recall"}, "_meta": MODERN_META}),
        ])

        self.assertEqual(snapshot(root), before)

    def test_fresh_on_disk_index_is_used_read_only(self) -> None:
        root = self.make_root()
        built = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "wiki_index.py"), "--root", str(root)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(built.returncode, 0, msg=built.stderr)
        before = snapshot(root)

        replies = self.by_id(self.converse(root, [call(1, "search", {"query": "recall"})])[0])

        self.assertFalse(replies[1]["result"]["isError"])
        self.assertEqual(snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
