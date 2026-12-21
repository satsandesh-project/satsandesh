"""The certificate store is read once, not once per AI client (a load test finding)."""

import ssl

from app import tls
from app.ai_client import AiClient, AiStage


def test_making_many_ai_clients_reads_the_certificates_once(monkeypatch):
    tls.ssl_context.cache_clear()
    real = ssl.create_default_context
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(ssl, "create_default_context", counted)
    urls = {stage: "http://ai.invalid" for stage in AiStage}
    for _ in range(5):
        AiClient(urls=urls).close()

    assert len(calls) == 1


def test_the_store_still_verifies_certificates():
    context = tls.ssl_context()

    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
