import socket
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from signal_desk import app as service, ingest
from signal_desk.security import BODY_LIMIT, REQUEST_LIMIT, TEXT_LIMIT


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNAL_DB", str(tmp_path / "desk.sqlite3"))
    monkeypatch.setenv("SIGNAL_OFFLINE", "1")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    return service.create_app()


@pytest.fixture
def client(app):
    return TestClient(app)


def test_security_headers_on_pages_and_errors(client):
    for path in ("/", "/scorecard", "/static/desk.js", "/unknown"):
        response = client.get(path)
        csp = response.headers["content-security-policy"]
        for rule in (
            "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data:",
            "connect-src 'self'", "frame-ancestors 'none'", "base-uri 'self'", "form-action 'self'",
        ):
            assert rule in csp.split("; ")
        assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"


def test_cross_origin_requests_are_not_authorized(client):
    response = client.options("/api/inject", headers={
        "Origin": "https://other.example", "Access-Control-Request-Method": "POST",
    })
    assert "access-control-allow-origin" not in response.headers
    for headers in ({"Origin": "https://other.example"}, {"Sec-Fetch-Site": "cross-site"}):
        response = client.post("/api/inject", data={"source": "Example", "text": "Evidence"}, headers=headers)
        assert response.status_code == 403
    response = client.post("/api/inject", data={"source": "Example"}, headers={"Origin": "http://testserver"})
    assert response.status_code == 422


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_body_is_rejected_before_parsing(client, chunked):
    block = b"x" * (BODY_LIMIT // 2 + 1)
    content = iter([block, block]) if chunked else block + block
    response = client.post("/api/inject", content=content,
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert response.status_code == 413
    assert "too large" in response.json()["message"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_inject_text_limit_and_request_content_type(client):
    response = client.post("/api/inject", data={"source": "Example", "text": "x" * (TEXT_LIMIT + 1)})
    assert response.status_code == 413
    assert "20,000 characters" in response.json()["message"]
    assert client.post("/api/inject", json={"source": "Example", "text": "Evidence"}).status_code == 415


@pytest.mark.parametrize(("content", "mime", "status"), [
    (b"not a PDF", "application/pdf", 415),
    (b"%PDF-1.7", "text/plain", 415),
    (b"%PDF-1.7", "application/pdf", 422),
    (b"%PDF-1.7" + b"x" * ingest.BYTE_LIMIT, "application/pdf", 413),
])
def test_invalid_pdf_returns_a_clear_client_error(client, content, mime, status):
    response = client.post("/api/inject", data={"source": "Example"}, files={"pdf": ("doc.pdf", content, mime)})
    assert response.status_code == status
    assert "PDF" in response.json()["message"]


@pytest.mark.parametrize("address", [
    "127.0.0.1", "169.254.169.254", "10.0.0.1", "[::1]", "[::ffff:127.0.0.1]", "224.0.0.1", "240.0.0.1",
])
def test_unsafe_addresses_are_rejected_before_any_connection(client, monkeypatch, address):
    fail = Mock(side_effect=AssertionError("an outbound connection was attempted"))
    monkeypatch.setattr(ingest.urllib3, "HTTPConnectionPool", fail)
    monkeypatch.setattr(ingest.urllib3, "HTTPSConnectionPool", fail)
    response = client.post("/api/inject", data={"source": "Example", "url": f"http://{address}/"})
    assert response.status_code == 400
    fail.assert_not_called()


def test_allowlisted_host_redirect_is_revalidated_and_connection_is_pinned(client, monkeypatch):
    lookup = socket.getaddrinfo
    monkeypatch.setattr(ingest.socket, "getaddrinfo", lambda host, port, **kwargs:
                        lookup("93.184.216.34" if host == "www.ril.com" else host, port, **kwargs))
    redirect = Mock(status=302, headers={"Location": "http://10.0.0.1/"})
    pool = Mock()
    pool.request.return_value = redirect
    https = Mock(return_value=pool)
    http = Mock()
    monkeypatch.setattr(ingest.urllib3, "HTTPSConnectionPool", https)
    monkeypatch.setattr(ingest.urllib3, "HTTPConnectionPool", http)

    result = client.post("/api/inject", data={"source": "Example", "url": "https://www.ril.com/item"},
                         headers={"Authorization": "Bearer incoming-credential", "Cookie": "session=example"})
    assert result.status_code == 400
    https.assert_called_once()
    assert https.call_args.args == ("93.184.216.34",)
    assert https.call_args.kwargs["server_hostname"] == "www.ril.com"
    assert pool.request.call_args.kwargs["headers"] == {"Host": "www.ril.com", "Accept-Encoding": "identity"}
    assert pool.request.call_args.kwargs["redirect"] is False
    redirect.close.assert_called_once()
    pool.close.assert_called_once()
    http.assert_not_called()


def test_mixed_dns_answers_are_rejected(monkeypatch):
    lookup = socket.getaddrinfo
    monkeypatch.setattr(ingest.socket, "getaddrinfo", lambda host, port, **kwargs:
                        lookup("93.184.216.34", port, **kwargs) + lookup("::1", port, **kwargs))
    with pytest.raises(ingest.UnsafeURL):
        ingest.public_endpoint("https://www.ril.com/")


def test_redirects_are_capped_at_three(monkeypatch):
    monkeypatch.setattr(ingest, "public_endpoint", lambda url: (ingest.valid_url(url), "93.184.216.34"))
    pool = Mock()
    pool.request.return_value = Mock(status=302, headers={"Location": "/next"})
    monkeypatch.setattr(ingest.urllib3, "HTTPSConnectionPool", lambda *args, **kwargs: pool)
    with pytest.raises(ingest.UnsafeURL):
        ingest.download("https://www.ril.com/")
    assert pool.request.call_count == 4


def test_public_fetch_reads_a_bounded_stream(monkeypatch):
    monkeypatch.setattr(ingest, "public_endpoint", lambda url: (ingest.valid_url(url), "93.184.216.34"))
    response = Mock(status=200, headers={"Content-Type": "text/plain"})
    response.read1.side_effect = [b"Public evidence", b""]
    pool = Mock()
    pool.request.return_value = response
    monkeypatch.setattr(ingest.urllib3, "HTTPConnectionPool", lambda address: pool)
    url = "http://www.ril.com/"

    assert ingest.download(url) == (b"Public evidence", url, "text/plain")
    assert pool.request.call_args.kwargs["timeout"].connect_timeout == ingest.CONNECT_TIMEOUT
    assert pool.request.call_args.kwargs["timeout"]._read == ingest.READ_TIMEOUT
    response.close.assert_called_once()

    monkeypatch.setattr(ingest, "BYTE_LIMIT", 5)
    response.read1.side_effect = [b"12345", b"6"]
    with pytest.raises(ingest.DocumentTooLarge):
        ingest.download(url)


def test_rate_limit_is_per_peer_and_ignores_arbitrary_forwarding_headers(app, client):
    for i in range(REQUEST_LIMIT):
        result = client.post("/api/inject", data={"source": "Example"}, headers={"X-Forwarded-For": f"192.0.2.{i}"})
        assert result.status_code == 422
    result = client.post("/api/inject", data={"source": "Example", "text": "Evidence"})
    assert result.status_code == 429
    assert int(result.headers["retry-after"]) > 0 and "Please wait" in result.json()["message"]
    other = TestClient(app, client=("192.0.2.30", 4567))
    assert other.post("/api/inject", data={"source": "Example"}).status_code == 422


def test_unexpected_errors_have_no_stack_path_or_secret(client, monkeypatch, caplog):
    def fail(_self, _doc_id):
        raise RuntimeError("private-marker /private/file.py")

    monkeypatch.setattr(service.Store, "document", fail)
    response = client.get("/api/evidence/not-found")
    assert response.status_code == 500
    assert response.json()["message"] == "The request could not be completed."
    assert "private-marker" not in response.text + caplog.text
    assert "Traceback" not in response.text and "/private/file.py" not in response.text
    assert response.headers["x-frame-options"] == "DENY"


def test_startup_warns_for_missing_model_key(app, caplog):
    with TestClient(app):
        assert "configured model provider has no API key" in caplog.text
