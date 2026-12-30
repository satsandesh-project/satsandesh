"""What each probe reads, against an in-memory gateway and made-up system files."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
from alerting import probes
from alerting.__main__ import settings_from_env

NOW = 1_000_000.0


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def values(samples):
    return {s.check: s.value for s in samples}


def down(request):
    raise httpx.ConnectError("refused", request=request)


def test_a_health_check_is_one_or_zero():
    ok = probes.health(client(lambda r: httpx.Response(200)), "gateway", "http://g/health")
    bad = probes.health(client(lambda r: httpx.Response(503)), "gateway", "http://g/health")
    gone = probes.health(client(down), "gateway", "http://g/health")
    assert [values(p(NOW))["gateway"] for p in (ok, bad, gone)] == [1.0, 0.0, 0.0]


def metric(key, value, sample=None, status="green"):
    return {"key": key, "status": status, "value": value, "sample": sample}


def test_metrics_become_readings():
    seen = {}

    def gateway(request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(
            200,
            json={
                "metrics": [
                    metric("queue_depth", 7),
                    metric("p90_latency_seconds", None, sample=0, status="no_data"),
                    metric("ai_readiness", 3, sample=4, status="red"),
                ]
            },
        )

    samples = probes.metrics(client(gateway), "http://g", "tok")(NOW)
    assert seen["auth"] == "Bearer tok"
    got = values(samples)
    assert got["metrics_access"] == 1.0 and got["queue_depth"] == 7
    assert got["p90_latency_seconds"] is None and got["ai_not_ready"] == 1
    assert got["failed_jobs"] is None  # not in the answer


def test_a_refused_token_is_its_own_failure():
    for code in (401, 403, 500):
        probe = probes.metrics(client(lambda r, c=code: httpx.Response(c)), "http://g", "tok")
        got = values(probe(NOW))
        assert got["metrics_access"] == 0.0 and got["queue_depth"] is None


def test_an_unreadable_answer_is_a_failure_too():
    probe = probes.metrics(client(lambda r: httpx.Response(200, text="<html>")), "http://g", "t")
    assert values(probe(NOW))["metrics_access"] == 0.0


def test_an_unreachable_gateway_or_no_token_is_unknown_not_a_token_problem():
    for probe in (
        probes.metrics(client(down), "http://g", "tok"),
        probes.metrics(client(down), "http://g", ""),
    ):
        got = values(probe(NOW))
        assert got["metrics_access"] is None and got["queue_depth"] is None


def token(claims):
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{part}.signature"


def test_days_left_on_the_monitors_own_token():
    probe = probes.token_expiry(token({"exp": NOW + 3 * 86400}))
    assert values(probe(NOW))["token_days_left"] == 3.0
    assert values(probes.token_expiry("not-a-jwt")(NOW))["token_days_left"] is None


def test_disk_memory_and_cpu(tmp_path):
    disk = probes.disk("/", usage=lambda p: (100, 85, 15))
    assert values(disk(NOW))["disk_used_percent"] == 85.0
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 1000 kB\nMemFree: 10 kB\nMemAvailable: 250 kB\n")
    assert values(probes.memory(meminfo)(NOW))["memory_used_percent"] == 75.0
    loadavg = tmp_path / "loadavg"
    loadavg.write_text("9.0 3.0 1.0 1/200 4242\n")
    assert values(probes.cpu(loadavg, cpus=4)(NOW))["cpu_load_percent"] == 75.0
    missing = tmp_path / "nowhere"
    assert values(probes.memory(missing)(NOW))["memory_used_percent"] is None
    assert values(probes.cpu(missing, cpus=4)(NOW))["cpu_load_percent"] is None


def test_certificate_days_left_and_lifetime():
    start = datetime.fromtimestamp(NOW, UTC) - timedelta(days=60)
    probe = probes.certificate("h", 443, dates=lambda h, p: (start, start + timedelta(days=90)))
    samples = {s.check: s for s in probe(NOW)}
    assert samples["tls_reachable"].value == 1.0
    assert (samples["tls_days_left"].value, samples["tls_days_left"].lifetime) == (30.0, 90.0)

    def refused(host, port):
        raise ConnectionRefusedError

    got = values(probes.certificate("h", 443, dates=refused)(NOW))
    assert got == {"tls_reachable": 0.0, "tls_days_left": None}


def test_the_real_certificate_reader_reads_a_certificate():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    start = datetime(2026, 1, 1, tzinfo=UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(start)
        .not_valid_after(start + timedelta(days=90))
        .sign(key, hashes.SHA256())
    )
    der = certificate.public_bytes(serialization.Encoding.DER)
    assert probes.validity(der) == (start, start + timedelta(days=90))


def test_settings_come_from_the_environment():
    s = settings_from_env(
        {
            "MONITOR_GATEWAY_URL": "http://g:8000/",
            "MONITOR_AI_SERVICES": "speech=http://s:1/health/ready, translation=http://m/health",
            "MONITOR_TLS": "console.example:8444",
            "MONITOR_INTERVAL_SECONDS": "60",
        }
    )
    assert s.gateway_url == "http://g:8000" and s.interval == 60
    assert s.ai_services == (
        ("speech", "http://s:1/health/ready"),
        ("translation", "http://m/health"),
    )
    assert s.tls == ("console.example", 8444)
    bare = settings_from_env({})
    assert bare.gateway_url == "http://gateway:8000" and bare.tls is None and not bare.ai_services
