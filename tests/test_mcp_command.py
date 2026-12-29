"""Start the server the way a coding agent does and talk to it over stdin and stdout."""

import json
import subprocess
import sys

import pytest

pytest.importorskip("mcp")


def test_a_coding_agent_can_start_the_server_and_list_its_tools():
    messages = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list", "params": {}},
    ]
    command = [sys.executable, "-m", "compatlab.cli", "mcp"]
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    ) as server:
        answers = {}
        for message in messages:
            server.stdin.write(json.dumps({"jsonrpc": "2.0"} | message) + "\n")
            server.stdin.flush()
            while "id" in message and message["id"] not in answers:
                line = server.stdout.readline()
                assert line, server.stderr.read()
                answer = json.loads(line)
                answers[answer.get("id")] = answer
        server.terminate()
    tools = {tool["name"] for tool in answers[2]["result"]["tools"]}
    assert tools == {"check_versions", "explain_error", "compatible_versions", "working_sets"}
