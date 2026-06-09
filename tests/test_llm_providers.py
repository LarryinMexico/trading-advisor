from io import BytesIO
from urllib.error import HTTPError

from trading_advisor.llm.providers import http_error_message


def test_http_error_message_includes_provider_error_body() -> None:
    error = HTTPError(
        url="https://api.groq.com/openai/v1/chat/completions",
        code=403,
        msg="Forbidden",
        hdrs={},
        fp=BytesIO(b'{"error":{"message":"error code: 1010"}}'),
    )

    assert http_error_message(error) == "HTTP Error 403: error code: 1010"
