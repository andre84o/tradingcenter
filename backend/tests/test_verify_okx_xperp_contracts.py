import base64
import hashlib
import hmac
import json

import pytest

import scripts.verify_okx_xperp_contracts as verify


INSTRUMENT_BTC = {
    "instId": "BTC-USD_UM_XPERP-310404",
    "instType": "FUTURES",
    "instFamily": "BTC-USD_UM",
    "ruleType": "xperp",
    "state": "live",
    "ctType": "linear",
    "ctVal": "0.0001",
    "ctValCcy": "BTC",
    "settleCcy": "USDC",
    "tickSz": "0.1",
    "lotSz": "1",
    "minSz": "1",
    "lever": "50",
    "expTime": "1933027200000",
    "uid": "should-never-appear",
}
INSTRUMENT_ETH = {
    **INSTRUMENT_BTC,
    "instId": "ETH-USD_UM_XPERP-310404",
    "instFamily": "ETH-USD_UM",
    "ctValCcy": "ETH",
}
SPOT_LIKE = {**INSTRUMENT_BTC, "instId": "BTC-USD-261225", "ruleType": "normal"}


def ok(data):
    return json.dumps({"code": "0", "msg": "", "data": data})


class FakeTransport:
    def __init__(self, *, funding_error=True, rate_limit_first=False):
        self.calls = []
        self.funding_error = funding_error
        self.rate_limit_first = rate_limit_first

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        path = url.split("eea.okx.com", 1)[1].split("?", 1)[0]
        if self.rate_limit_first and len(self.calls) == 1:
            return 429, json.dumps({"code": "50011", "msg": "Too Many Requests"})
        if path == "/api/v5/public/time":
            return 200, ok([{"ts": "1792411200000"}])
        if path == "/api/v5/public/instruments":
            return 200, ok([INSTRUMENT_BTC, INSTRUMENT_ETH, SPOT_LIKE])
        if path == "/api/v5/public/funding-rate" and self.funding_error:
            return 200, json.dumps(
                {"code": "51001", "msg": "Instrument ID does not exist", "data": []}
            )
        if path == "/api/v5/account/config":
            return 200, ok([{
                "acctLv": "2", "posMode": "net_mode", "perm": "read_only",
                "uid": "123456", "mainUid": "999", "label": "vps", "ip": "1.2.3.4",
            }])
        if path == "/api/v5/account/positions":
            return 200, ok([{"instId": "x", "pos": "5"}])
        if path == "/api/v5/account/trade-fee":
            return 200, ok([{"makerU": "-0.0002", "takerU": "-0.0005"}])
        return 200, ok([{"echo": path}])


def client(transport, credentials=None):
    return verify.ReadOnlyOKXClient(
        base_url="https://eea.okx.com",
        user_agent=verify.DEFAULT_USER_AGENT,
        credentials=credentials,
        transport=transport,
        sleep=lambda _seconds: None,
    )


CREDS = {"key": "KEY-abcdef", "secret": "SECRET-123456", "passphrase": "PASS-xyz"}


def test_signature_matches_okx_hmac_sha256_base64_contract():
    expected = base64.b64encode(
        hmac.new(
            b"SECRET-123456",
            b"2026-10-22T10:00:00.000ZGET/api/v5/account/config",
            hashlib.sha256,
        ).digest()
    ).decode()
    assert verify.sign(
        secret="SECRET-123456",
        timestamp="2026-10-22T10:00:00.000Z",
        method="get",
        request_path="/api/v5/account/config",
    ) == expected


def test_only_allow_listed_get_paths_are_possible():
    transport = FakeTransport()
    c = client(transport, CREDS)
    with pytest.raises(verify.VerificationError):
        c.get("/api/v5/trade/order")
    with pytest.raises(verify.VerificationError):
        c.get("/api/v5/account/set-leverage", private=True)
    with pytest.raises(verify.VerificationError):
        client(transport).get("/api/v5/account/config", private=True)
    assert transport.calls == []
    assert not any("/trade/" in path for path in verify.PRIVATE_PATHS | verify.PUBLIC_PATHS)
    assert not any("set-" in path for path in verify.PRIVATE_PATHS)


def test_user_agent_is_explicit_and_public_calls_are_unsigned():
    transport = FakeTransport()
    client(transport).get("/api/v5/public/time")
    _, headers = transport.calls[0]
    assert headers["User-Agent"] == "TradingCenter-ConnectivityCheck/1.0"
    assert "OK-ACCESS-KEY" not in headers


def test_rate_limit_is_retried_with_backoff():
    transport = FakeTransport(rate_limit_first=True)
    result = client(transport).get("/api/v5/public/time")
    assert result["http_status"] == 200
    assert len(transport.calls) == 2


def test_report_resolves_unique_live_xperp_and_scrubs_account_identity():
    transport = FakeTransport()
    report = verify.run_verification(
        client(transport, CREDS), bases=("BTC", "ETH"), private=True,
        now_ms=lambda: 1792411200500,
    )
    btc = report["xperps"]["BTC"]
    assert btc["resolution"] == "unique_live_xperp"
    assert btc["resolved_inst_id"] == "BTC-USD_UM_XPERP-310404"
    assert btc["instruments"][0]["ctType"] == "linear"
    assert "uid" in btc["instruments"][0]["unknown_fields"]
    assert "uid" not in btc["instruments"][0]
    assert btc["funding"]["status"] == "no_funding_data"
    assert "Not proof" in btc["funding"]["interpretation"]
    assert report["account_config"]["fields"] == {
        "acctLv": "2", "posMode": "net_mode", "perm": "read_only",
    }
    assert report["open_futures_positions"] == {
        "http_status": 200, "okx_code": "0", "okx_msg": "", "count": 1,
    }
    assert report["server_time"]["local_minus_server_ms"] == 500
    text = json.dumps(report)
    for forbidden in ("123456", "999", "1.2.3.4", "KEY-abcdef", "SECRET-123456", "PASS-xyz"):
        assert forbidden not in text
    index_calls = [url for url, _ in transport.calls if "index-tickers" in url]
    assert index_calls and "instId=BTC-USD" in index_calls[0]


def test_ambiguous_or_missing_xperp_is_reported_not_guessed():
    grouped = verify.select_xperp_instruments(
        [INSTRUMENT_BTC, {**INSTRUMENT_BTC, "instId": "BTC-USD_UM_XPERP-320101"}],
        ("BTC", "SOL"),
    )
    assert len(grouped["BTC"]) == 2
    assert grouped["SOL"] == []


def test_env_file_parsing_and_credential_names_without_values():
    env = verify.parse_env_file(
        "# comment\nexport OKX_API_KEY='k1234'\nOKX_API_SECRET=\"s1234\"\n"
        "OKX_API_PASSPHRASE=p1234\nOTHER=1\n"
    )
    creds, names = verify.select_credentials(env)
    assert creds == {"key": "k1234", "secret": "s1234", "passphrase": "p1234"}
    assert names == {
        "key": "OKX_API_KEY", "secret": "OKX_API_SECRET",
        "passphrase": "OKX_API_PASSPHRASE",
    }
    none, problem = verify.select_credentials({"OKX_API_KEY": "k"})
    assert none is None and problem["role"] == "secret"


def test_scrubber_removes_credential_values_everywhere():
    scrub = verify.Scrubber(["SECRET-123456", "abc"])
    assert scrub.payload({"a": ["x SECRET-123456 y"], "SECRET-123456": 1}) == {
        "a": ["x [REDACTED] y"], "[REDACTED]": 1,
    }
    # Values shorter than four characters are not treated as secrets.
    assert scrub.text("abc") == "abc"


def test_main_prints_names_but_never_values(tmp_path, monkeypatch, capsys):
    env_file = tmp_path / "okx.env"
    env_file.write_text(
        "OKX_API_KEY=KEY-abcdef\nOKX_API_SECRET=SECRET-123456\n"
        "OKX_API_PASSPHRASE=PASS-xyz\n"
    )
    transport = FakeTransport()
    original = verify.ReadOnlyOKXClient.__init__

    def patched(self, **kwargs):
        kwargs["transport"] = transport
        kwargs["sleep"] = lambda _s: None
        original(self, **kwargs)

    monkeypatch.setattr(verify.ReadOnlyOKXClient, "__init__", patched)
    output = tmp_path / "report.json"
    assert verify.main(["--env-file", str(env_file), "--output", str(output)]) == 0
    printed = capsys.readouterr().out
    written = output.read_text()
    for secret in ("KEY-abcdef", "SECRET-123456", "PASS-xyz"):
        assert secret not in printed
        assert secret not in written
    assert "key=OKX_API_KEY" in printed
    assert "posMode=net_mode" in printed
    signed = [headers for url, headers in transport.calls if "/account/" in url]
    assert signed and all(h["OK-ACCESS-KEY"] == "KEY-abcdef" for h in signed)


def test_main_refuses_plain_http_and_missing_credentials(tmp_path):
    assert verify.main(["--base-url", "http://eea.okx.com", "--public-only"]) == 2
    assert verify.main([]) == 2
    empty = tmp_path / "empty.env"
    empty.write_text("NOTHING=1\n")
    assert verify.main(["--env-file", str(empty)]) == 2
