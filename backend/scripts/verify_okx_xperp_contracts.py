"""Read-only verification of OKX EEA X-Perps contract terms.

Standalone on purpose: standard library only, so the operator can run it on
the VPS without switching the deploy checkout off ``main`` and without the
backend virtualenv (docs/okx-futures-long-short.md, "VPS verification").

What it does:

* public GET requests: server time, FUTURES instruments, ticker, mark price,
  index ticker, funding rate, price limit, open interest, order book and
  position tiers for the X-Perps instruments of the requested base assets;
* when credentials are available, signed GET requests to a fixed allow-list of
  read-only account endpoints (account config, account instruments, trade fee,
  leverage info, and the *number* of open FUTURES positions).

What it never does: POST/PUT/DELETE, order placement, leverage changes, account
mutation, or printing credentials. Only allow-listed fields of the account
config are kept, and every output string is scrubbed for the credential values
before it is printed or written.

The report says what OKX returned. It does not decide that a contract model is
supported; TradingCenter's adapter does that from the same fields.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCRIPT_VERSION = "okx-xperp-verification-v1"
DEFAULT_BASE_URL = "https://eea.okx.com"
# OKX EEA answered HTTP 403 to the default ``Python-urllib/3.x`` agent and
# HTTP 200 to this one (verified from the VPS before this script existed).
DEFAULT_USER_AGENT = "TradingCenter-ConnectivityCheck/1.0"
DEFAULT_BASES = ("BTC", "ETH")
REQUEST_TIMEOUT_SECONDS = 10.0
PACING_SECONDS = 0.25
MAX_RATE_LIMIT_RETRIES = 3

PUBLIC_PATHS = frozenset({
    "/api/v5/public/time",
    "/api/v5/public/instruments",
    "/api/v5/market/ticker",
    "/api/v5/public/mark-price",
    "/api/v5/market/index-tickers",
    "/api/v5/public/funding-rate",
    "/api/v5/public/price-limit",
    "/api/v5/public/open-interest",
    "/api/v5/market/books",
    "/api/v5/public/position-tiers",
})
PRIVATE_PATHS = frozenset({
    "/api/v5/account/config",
    "/api/v5/account/instruments",
    "/api/v5/account/trade-fee",
    "/api/v5/account/leverage-info",
    "/api/v5/account/positions",
})
# Only these account-config fields are reported; uid, mainUid, label, ip and
# similar identity fields are dropped.
ACCOUNT_CONFIG_FIELDS = (
    "acctLv",
    "posMode",
    "perm",
    "ctIsoMode",
    "mgnIsoMode",
    "autoLoan",
    "greeksType",
    "level",
    "levelTmp",
    "spotOffsetType",
    "type",
)
CREDENTIAL_SUFFIXES = {
    "key": ("API_KEY", "APIKEY", "ACCESS_KEY"),
    "secret": ("API_SECRET", "SECRET_KEY", "SECRET"),
    "passphrase": ("PASSPHRASE", "API_PASSPHRASE"),
}

Transport = Callable[[str, dict[str, str]], tuple[int, str]]


class VerificationError(RuntimeError):
    pass


def _utc_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def parse_env_file(text: str) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines without executing anything."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if name:
            values[name] = value
    return values


def select_credentials(
    env: dict[str, str],
) -> tuple[dict[str, str] | None, dict[str, str]]:
    """Pick OKX key/secret/passphrase by name.

    Returns the credentials (or None) and the variable *names* used, so the
    report can say which names were read without revealing a value.
    """
    chosen: dict[str, str] = {}
    names: dict[str, str] = {}
    okx_names = sorted(
        name for name in env if name.upper().startswith("OKX")
    )
    for role, suffixes in CREDENTIAL_SUFFIXES.items():
        matches = [
            name for name in okx_names
            if any(name.upper().endswith(suffix) for suffix in suffixes)
            and env.get(name)
        ]
        if role == "secret":
            matches = [
                name for name in matches
                if not name.upper().endswith(CREDENTIAL_SUFFIXES["key"])
            ]
        if role == "key":
            matches = [
                name for name in matches
                if not name.upper().endswith(("SECRET_KEY",))
            ]
        if len(matches) != 1:
            return None, {
                "status": (
                    "missing" if not matches else "ambiguous"
                ),
                "role": role,
                "candidates": ",".join(matches),
            }
        names[role] = matches[0]
        chosen[role] = env[matches[0]]
    return chosen, names


class Scrubber:
    def __init__(self, secrets: list[str]) -> None:
        self._secrets = sorted(
            {value for value in secrets if value and len(value) >= 4},
            key=len,
            reverse=True,
        )

    def text(self, value: str) -> str:
        for secret in self._secrets:
            value = value.replace(secret, "[REDACTED]")
        return value

    def payload(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.payload(item) for item in value]
        if isinstance(value, dict):
            return {
                self.text(str(key)): self.payload(item)
                for key, item in value.items()
            }
        return value


def sign(
    *,
    secret: str,
    timestamp: str,
    method: str,
    request_path: str,
    body: str = "",
) -> str:
    message = f"{timestamp}{method.upper()}{request_path}{body}"
    digest = hmac.new(
        secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def urllib_transport(url: str, headers: dict[str, str]) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(
            request, timeout=REQUEST_TIMEOUT_SECONDS,
        ) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body


class ReadOnlyOKXClient:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        credentials: dict[str, str] | None,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        self._credentials = credentials
        self._transport = transport
        self._sleep = sleep

    def get(
        self,
        path: str,
        params: dict[str, str] | None = None,
        *,
        private: bool = False,
    ) -> dict[str, Any]:
        allowed = PRIVATE_PATHS if private else PUBLIC_PATHS
        if path not in allowed:
            raise VerificationError(f"path not allow-listed: {path}")
        if private and not self._credentials:
            raise VerificationError("private request without credentials")
        query = urllib.parse.urlencode(params or {})
        request_path = f"{path}?{query}" if query else path
        attempt = 0
        while True:
            headers = {
                "Accept": "application/json",
                "User-Agent": self.user_agent,
            }
            if private:
                assert self._credentials is not None
                timestamp = _utc_iso()
                headers.update({
                    "OK-ACCESS-KEY": self._credentials["key"],
                    "OK-ACCESS-SIGN": sign(
                        secret=self._credentials["secret"],
                        timestamp=timestamp,
                        method="GET",
                        request_path=request_path,
                    ),
                    "OK-ACCESS-TIMESTAMP": timestamp,
                    "OK-ACCESS-PASSPHRASE": self._credentials[
                        "passphrase"
                    ],
                })
            started = time.monotonic()
            try:
                status, body = self._transport(
                    f"{self.base_url}{request_path}", headers,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                return {
                    "request": request_path,
                    "http_status": None,
                    "transport_error": type(exc).__name__,
                }
            elapsed_ms = int((time.monotonic() - started) * 1000)
            try:
                payload = json.loads(body)
            except ValueError:
                payload = None
            code = (
                str(payload.get("code"))
                if isinstance(payload, dict)
                else None
            )
            rate_limited = status == 429 or code == "50011"
            if rate_limited and attempt < MAX_RATE_LIMIT_RETRIES:
                attempt += 1
                self._sleep(PACING_SECONDS * (2 ** attempt))
                continue
            self._sleep(PACING_SECONDS)
            result: dict[str, Any] = {
                "request": request_path,
                "http_status": status,
                "elapsed_ms": elapsed_ms,
                "okx_code": code,
                "okx_msg": (
                    str(payload.get("msg", ""))[:200]
                    if isinstance(payload, dict)
                    else None
                ),
            }
            if isinstance(payload, dict):
                result["data"] = payload.get("data")
            else:
                result["non_json_body_prefix"] = body[:120]
            return result


def _ok(result: dict[str, Any]) -> bool:
    return (
        result.get("http_status") == 200
        and result.get("okx_code") == "0"
    )


def _rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    data = result.get("data")
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def select_xperp_instruments(
    rows: list[dict[str, Any]],
    bases: tuple[str, ...],
) -> dict[str, list[dict[str, Any]]]:
    """Group live and non-live X-Perps rows by requested base asset."""
    selected: dict[str, list[dict[str, Any]]] = {
        base: [] for base in bases
    }
    for row in rows:
        if str(row.get("ruleType", "")).lower() != "xperp":
            continue
        inst_id = str(row.get("instId", ""))
        family = str(row.get("instFamily") or row.get("uly") or "")
        for base in bases:
            prefix = f"{base}-"
            if inst_id.startswith(prefix) or family.startswith(prefix):
                selected[base].append(row)
    return selected


def classify_instrument(row: dict[str, Any]) -> dict[str, Any]:
    """Facts TradingCenter's adapter needs, as OKX returned them."""
    keys = (
        "instId", "instType", "instFamily", "uly", "ruleType", "state",
        "ctType", "ctVal", "ctValCcy", "ctMult", "settleCcy", "quoteCcy",
        "baseCcy", "tickSz", "lotSz", "minSz", "maxLmtSz", "maxMktSz",
        "maxLmtAmt", "maxMktAmt", "lever", "listTime", "expTime",
        "alias", "contTdSwTime", "openType", "instCategory", "groupId",
    )
    facts = {key: row.get(key) for key in keys if key in row}
    exp_raw = str(row.get("expTime") or "")
    if exp_raw.isdigit():
        facts["expTime_utc"] = datetime.fromtimestamp(
            int(exp_raw) / 1000, tz=timezone.utc,
        ).isoformat()
    list_raw = str(row.get("listTime") or "")
    if list_raw.isdigit():
        facts["listTime_utc"] = datetime.fromtimestamp(
            int(list_raw) / 1000, tz=timezone.utc,
        ).isoformat()
    facts["unknown_fields"] = sorted(
        key for key in row if key not in keys
    )
    return facts


def summarize_funding(result: dict[str, Any]) -> dict[str, Any]:
    if _ok(result) and _rows(result):
        row = _rows(result)[0]
        return {
            "status": "funding_data_returned",
            "fields": {
                key: row.get(key)
                for key in (
                    "fundingRate", "nextFundingRate", "fundingTime",
                    "nextFundingTime", "method", "formulaType",
                    "interestRate", "impactValue", "maxFundingRate",
                    "minFundingRate", "settState", "settFundingRate",
                    "premium", "ts",
                )
                if key in row
            },
        }
    return {
        "status": "no_funding_data",
        "http_status": result.get("http_status"),
        "okx_code": result.get("okx_code"),
        "okx_msg": result.get("okx_msg"),
        "interpretation": (
            "Not proof that the contract has no funding. Compare with the "
            "official X-Perps contract terms before treating funding as "
            "absent."
        ),
    }


def run_verification(
    client: ReadOnlyOKXClient,
    *,
    bases: tuple[str, ...],
    private: bool,
    now_ms: Callable[[], int] = lambda: int(time.time() * 1000),
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "script_version": SCRIPT_VERSION,
        "generated_at": _utc_iso(),
        "base_url": client.base_url,
        "user_agent": client.user_agent,
        "read_only": True,
        "private_endpoints_used": private,
    }
    time_result = client.get("/api/v5/public/time")
    server_ms = None
    if _ok(time_result) and _rows(time_result):
        server_ms = int(_rows(time_result)[0].get("ts", 0) or 0)
    report["server_time"] = {
        "http_status": time_result.get("http_status"),
        "okx_code": time_result.get("okx_code"),
        "server_ms": server_ms,
        "local_minus_server_ms": (
            now_ms() - server_ms if server_ms else None
        ),
    }

    instruments = client.get(
        "/api/v5/public/instruments", {"instType": "FUTURES"},
    )
    all_rows = _rows(instruments)
    report["public_futures_instruments"] = {
        "http_status": instruments.get("http_status"),
        "okx_code": instruments.get("okx_code"),
        "okx_msg": instruments.get("okx_msg"),
        "transport_error": instruments.get("transport_error"),
        "count": len(all_rows),
        "rule_types": sorted({
            str(row.get("ruleType")) for row in all_rows
        }),
        "ct_types": sorted({
            str(row.get("ctType")) for row in all_rows
        }),
        "settle_ccys": sorted({
            str(row.get("settleCcy")) for row in all_rows
        }),
    }
    grouped = select_xperp_instruments(all_rows, bases)
    per_base: dict[str, Any] = {}
    for base, rows in grouped.items():
        live = [row for row in rows if row.get("state") == "live"]
        entry: dict[str, Any] = {
            "xperp_rows": len(rows),
            "live_rows": len(live),
            "instruments": [classify_instrument(row) for row in rows],
        }
        if len(live) != 1:
            entry["resolution"] = (
                "no_live_xperp" if not live else "ambiguous_live_xperp"
            )
            per_base[base] = entry
            continue
        row = live[0]
        inst_id = str(row["instId"])
        family = str(row.get("instFamily") or row.get("uly") or "")
        entry["resolution"] = "unique_live_xperp"
        entry["resolved_inst_id"] = inst_id
        entry["ticker"] = client.get(
            "/api/v5/market/ticker", {"instId": inst_id},
        )
        entry["mark_price"] = client.get(
            "/api/v5/public/mark-price",
            {"instType": "FUTURES", "instId": inst_id},
        )
        index_id = family.split("_", 1)[0] if family else ""
        if index_id:
            entry["index_ticker"] = client.get(
                "/api/v5/market/index-tickers", {"instId": index_id},
            )
        funding = client.get(
            "/api/v5/public/funding-rate", {"instId": inst_id},
        )
        entry["funding_rate_raw"] = funding
        entry["funding"] = summarize_funding(funding)
        entry["price_limit"] = client.get(
            "/api/v5/public/price-limit", {"instId": inst_id},
        )
        entry["open_interest"] = client.get(
            "/api/v5/public/open-interest",
            {"instType": "FUTURES", "instId": inst_id},
        )
        entry["order_book_5"] = client.get(
            "/api/v5/market/books", {"instId": inst_id, "sz": "5"},
        )
        tiers: dict[str, Any] = {}
        for mode in ("isolated", "cross"):
            params = {"instType": "FUTURES", "tdMode": mode}
            if family:
                params["instFamily"] = family
            tiers[mode] = client.get(
                "/api/v5/public/position-tiers", params,
            )
        entry["position_tiers"] = tiers
        if private:
            entry["account_instrument"] = client.get(
                "/api/v5/account/instruments",
                {"instType": "FUTURES", "instId": inst_id},
                private=True,
            )
            fee_params = {"instType": "FUTURES"}
            if family:
                fee_params["instFamily"] = family
            entry["trade_fee"] = client.get(
                "/api/v5/account/trade-fee", fee_params, private=True,
            )
            leverage: dict[str, Any] = {}
            for mode in ("isolated", "cross"):
                leverage[mode] = client.get(
                    "/api/v5/account/leverage-info",
                    {"instId": inst_id, "mgnMode": mode},
                    private=True,
                )
            entry["leverage_info"] = leverage
        per_base[base] = entry
    report["xperps"] = per_base

    if private:
        config = client.get("/api/v5/account/config", private=True)
        rows = _rows(config)
        report["account_config"] = {
            "http_status": config.get("http_status"),
            "okx_code": config.get("okx_code"),
            "okx_msg": config.get("okx_msg"),
            "fields": (
                {
                    key: rows[0].get(key)
                    for key in ACCOUNT_CONFIG_FIELDS
                    if key in rows[0]
                }
                if rows
                else {}
            ),
        }
        positions = client.get(
            "/api/v5/account/positions",
            {"instType": "FUTURES"},
            private=True,
        )
        report["open_futures_positions"] = {
            "http_status": positions.get("http_status"),
            "okx_code": positions.get("okx_code"),
            "okx_msg": positions.get("okx_msg"),
            # Count only: no sizes, prices, balances or identifiers.
            "count": len(_rows(positions)),
        }
    return report


def summary_lines(report: dict[str, Any]) -> list[str]:
    lines = [
        f"script={report['script_version']} read_only=true "
        f"private={report['private_endpoints_used']}",
        "server_time "
        f"http={report['server_time']['http_status']} "
        f"skew_ms={report['server_time']['local_minus_server_ms']}",
    ]
    listing = report["public_futures_instruments"]
    lines.append(
        f"futures_instruments http={listing['http_status']} "
        f"code={listing['okx_code']} "
        f"transport_error={listing['transport_error']} "
        f"count={listing['count']} "
        f"ruleTypes={listing['rule_types']} ctTypes={listing['ct_types']} "
        f"settleCcys={listing['settle_ccys']}"
    )
    for base, entry in report.get("xperps", {}).items():
        lines.append(
            f"{base}: resolution={entry['resolution']} "
            f"live={entry['live_rows']} rows={entry['xperp_rows']}"
        )
        for facts in entry["instruments"]:
            lines.append(
                "  "
                + " ".join(
                    f"{key}={facts.get(key)}"
                    for key in (
                        "instId", "state", "instFamily", "ctType",
                        "ctVal", "ctValCcy", "ctMult", "settleCcy",
                        "tickSz", "lotSz", "minSz", "lever",
                        "expTime_utc",
                    )
                )
            )
        if entry.get("resolution") != "unique_live_xperp":
            continue
        for name in (
            "ticker", "mark_price", "index_ticker", "price_limit",
            "open_interest", "order_book_5",
        ):
            result = entry.get(name)
            if result is not None:
                lines.append(
                    f"  {name}: http={result.get('http_status')} "
                    f"code={result.get('okx_code')}"
                )
        lines.append(f"  funding: {entry['funding']['status']}")
        for mode, result in entry["position_tiers"].items():
            lines.append(
                f"  position_tiers[{mode}]: "
                f"http={result.get('http_status')} "
                f"code={result.get('okx_code')} "
                f"tiers={len(_rows(result))}"
            )
        if "trade_fee" in entry:
            fee_rows = _rows(entry["trade_fee"])
            fee = fee_rows[0] if fee_rows else {}
            groups = ",".join(
                f"{group.get('groupId')}:maker={group.get('maker')}"
                f"/taker={group.get('taker')}"
                for group in fee.get("feeGroup") or []
                if isinstance(group, dict)
            )
            lines.append(
                f"  trade_fee: http={entry['trade_fee'].get('http_status')} "
                f"code={entry['trade_fee'].get('okx_code')} "
                f"level={fee.get('level')} feeGroups={groups or '-'}"
            )
            account_rows = _rows(entry.get("account_instrument", {}))
            if account_rows:
                account = account_rows[0]
                lines.append(
                    f"  account_instrument: ruleType={account.get('ruleType')} "
                    f"groupId={account.get('groupId')} "
                    f"settleCcy={account.get('settleCcy')}"
                )
    if "account_config" in report:
        fields = report["account_config"]["fields"]
        lines.append(
            f"account_config: acctLv={fields.get('acctLv')} "
            f"posMode={fields.get('posMode')} perm={fields.get('perm')}"
        )
        lines.append(
            "open_futures_positions: "
            f"count={report['open_futures_positions']['count']}"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT)
    parser.add_argument(
        "--env-file",
        help="Read OKX read-only credentials from this KEY=VALUE file.",
    )
    parser.add_argument(
        "--public-only",
        action="store_true",
        help="Skip the signed account endpoints.",
    )
    parser.add_argument(
        "--base",
        action="append",
        help="Base asset to verify (repeatable). Default: BTC and ETH.",
    )
    parser.add_argument(
        "--output",
        help="Write the full scrubbed JSON report to this path.",
    )
    args = parser.parse_args(argv)
    if not args.base_url.startswith("https://"):
        print("ERROR: --base-url must use https", file=sys.stderr)
        return 2

    credentials = None
    secrets: list[str] = []
    if not args.public_only:
        if not args.env_file:
            print(
                "ERROR: pass --env-file or --public-only", file=sys.stderr,
            )
            return 2
        try:
            env = parse_env_file(Path(args.env_file).read_text("utf-8"))
        except OSError as exc:
            print(
                f"ERROR: cannot read env file ({type(exc).__name__})",
                file=sys.stderr,
            )
            return 2
        credentials, names = select_credentials(env)
        if credentials is None:
            print(
                "ERROR: OKX credentials not identified in env file: "
                f"{names['role']} {names['status']} "
                f"(candidate names: {names['candidates'] or '-'})",
                file=sys.stderr,
            )
            return 2
        secrets = list(credentials.values())
        print(
            "credentials: read variable names "
            f"key={names['key']} secret={names['secret']} "
            f"passphrase={names['passphrase']} (values not shown)"
        )
    scrubber = Scrubber(secrets)
    client = ReadOnlyOKXClient(
        base_url=args.base_url,
        user_agent=args.user_agent,
        credentials=credentials,
    )
    bases = tuple(
        base.strip().upper() for base in (args.base or DEFAULT_BASES)
    )
    report = scrubber.payload(
        run_verification(
            client, bases=bases, private=credentials is not None,
        )
    )
    for line in summary_lines(report):
        print(scrubber.text(line))
    if args.output:
        Path(args.output).write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
