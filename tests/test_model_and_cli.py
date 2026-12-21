import json
from pathlib import Path

import httpx
import pytest

from text_to_sql_agent import QueryRejected, ReadOnlyDatabase, TextToSqlAgent
from text_to_sql_agent.cli import main
from text_to_sql_agent.planners import OpenAIPlanner
from text_to_sql_agent.sample import DEMO_EXPOSURE


def test_cli_offline_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["Show paid revenue by region", "--max-rows", "2"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["query"]["parameters"] == ["paid"]
    assert output["result"]["rows"] == [["north", 10_000], ["south", 8_200]]
    assert output["result"]["truncated"] is True


def test_cli_rejected_question_keeps_stdout_clean(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["Find me a restaurant"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Query rejected" in captured.err


def test_model_request_uses_only_question_and_exposed_schema(sample_path: Path) -> None:
    def mock_provider(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert request.headers["accept-encoding"] == "identity"
        payload = json.loads(request.content)
        assert payload["response_format"]["json_schema"]["strict"]
        assert payload["messages"][-1]["content"] == "Find our first order"
        assert "orders(" in request.content.decode()
        assert b"internal_note" not in request.content
        assert b"Cedar Studio" not in request.content
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "sql": "SELECT order_id FROM orders ORDER BY order_id LIMIT ?",
                                    "parameters": [1],
                                }
                            ),
                        },
                    },
                ],
            },
        )

    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    with httpx.Client(transport=httpx.MockTransport(mock_provider)) as client:
        result = TextToSqlAgent(db, OpenAIPlanner(client, "test-key")).ask("Find our first order")
    assert result.result.rows == ((1,),)


@pytest.mark.parametrize(
    ("response_status", "body", "error"),
    [
        (429, b"{}", "request failed"),
        (200, b"garbled response", "invalid query plan"),
        (200, b"a" * 65_537, "size limit"),
    ],
)
def test_model_transport_and_response_failures(
    sample_path: Path, response_status: int, body: bytes, error: str
) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(response_status, content=body))
    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(QueryRejected, match=error),
    ):
        TextToSqlAgent(db, OpenAIPlanner(client, "test-key")).ask("Count the orders")


def test_model_rejects_compressed_responses(sample_path: Path) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=b"")
    )
    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(QueryRejected, match="unsupported content encoding"),
    ):
        TextToSqlAgent(db, OpenAIPlanner(client, "test-key")).ask("Count the orders")


def test_model_refuses_redirects_even_if_client_allows_them(sample_path: Path) -> None:
    requests = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://example.com/"})

    db = ReadOnlyDatabase(sample_path, DEMO_EXPOSURE)
    with (
        httpx.Client(transport=httpx.MockTransport(redirect), follow_redirects=True) as client,
        pytest.raises(QueryRejected, match="request failed"),
    ):
        TextToSqlAgent(db, OpenAIPlanner(client, "test-key")).ask("Count the orders")
    assert len(requests) == 1
