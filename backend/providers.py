"""Normalized market-data contracts and deterministic cross-source validation.

No network provider is enabled in this phase. Adapters must preserve provenance
and must not claim real-time status unless the upstream entitlement confirms it.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Any, Protocol
import math

MARKET_TIMEZONES = {"CN": "Asia/Shanghai", "US": "America/New_York", "HK": "Asia/Hong_Kong"}
DATA_STATES = {"realtime", "delayed", "close", "historical", "estimated", "missing", "abnormal", "unverified"}

class ProviderError(ValueError):
    pass

class MarketDataProvider(Protocol):
    name: str
    async def get_quotes(self, symbols: list[str]) -> list[dict[str, Any]]: ...
    async def get_bars(self, symbol: str, interval: str, limit: int = 300) -> list[dict[str, Any]]: ...

class NewsProvider(Protocol):
    name: str
    async def search_news(self, query: str, since: str | None = None) -> list[dict[str, Any]]: ...

def parse_time(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        # Unix timestamps are seconds; reject likely millisecond values explicitly.
        if not math.isfinite(float(value)) or abs(float(value)) > 100_000_000_000:
            raise ProviderError("时间戳必须是秒级 Unix 时间")
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if not isinstance(value, str):
        raise ProviderError("时间戳必须是 ISO-8601 或 Unix 秒")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProviderError("时间戳格式无效") from exc
    if dt.tzinfo is None:
        raise ProviderError("时间戳必须包含时区")
    return dt.astimezone(timezone.utc)

def normalize_quote(raw: dict[str, Any]) -> dict[str, Any]:
    required = ("symbol", "market", "price", "currency", "source")
    missing = [k for k in required if k not in raw or raw[k] in (None, "")]
    if missing:
        raise ProviderError("报价缺少字段: " + ", ".join(missing))
    market = str(raw["market"]).upper()
    if market not in MARKET_TIMEZONES:
        raise ProviderError("market 必须是 CN、US 或 HK")
    try:
        price = float(raw["price"])
    except (TypeError, ValueError) as exc:
        raise ProviderError("price 必须是数字") from exc
    if not math.isfinite(price) or price <= 0:
        raise ProviderError("price 必须是大于0的有限数字")
    received = parse_time(raw.get("received_at") or datetime.now(timezone.utc).isoformat())
    state = str(raw.get("data_state", "unverified"))
    exchange_raw = raw.get("exchange_time")
    if exchange_raw in (None, "") and state in {"realtime", "delayed", "close", "historical"}:
        raise ProviderError("可信数据状态必须提供 exchange_time")
    exchange = parse_time(exchange_raw) if exchange_raw not in (None, "") else None
    delay = max(0, int((received - exchange).total_seconds())) if exchange else None
    if state not in DATA_STATES:
        raise ProviderError("未知 data_state")
    return {
        "symbol": str(raw["symbol"]).strip().upper(), "market": market,
        "price": price, "currency": str(raw["currency"]).upper(),
        "exchange_time": exchange.isoformat() if exchange else None, "received_at": received.isoformat(),
        "source": str(raw["source"]).strip(), "upstream_source": raw.get("upstream_source"),
        "delay_seconds": delay, "data_state": state,
        "unit": raw.get("unit", "price_per_share"),
    }

def compare_quotes(quotes: list[dict[str, Any]], tolerance_pct: float = 0.5, max_age_seconds: int = 900) -> dict[str, Any]:
    """Compare same-symbol quotes. Never averages conflicting sources."""
    if not 0 <= tolerance_pct <= 20:
        raise ProviderError("tolerance_pct 超出范围")
    normalized = [normalize_quote(q) for q in quotes]
    if len(normalized) < 2:
        return {"status": "insufficient_sources", "independent_sources": 0, "quotes": normalized,
                "price_spread_pct": None, "allow_high_confidence": False,
                "note": "至少需要两个可用来源才能交叉验证。"}
    keys = {(q["symbol"], q["market"], q["currency"], q["unit"]) for q in normalized}
    if len(keys) != 1:
        raise ProviderError("只能比较相同标的、市场、币种和价格单位")
    # A common upstream source is not independent evidence.
    identities = {q["upstream_source"] or q["source"] for q in normalized}
    independent = len(identities)
    prices = [q["price"] for q in normalized]
    mid = sorted(prices)[len(prices)//2] if len(prices) % 2 else sum(sorted(prices)[len(prices)//2-1:len(prices)//2+1])/2
    spread = (max(prices) - min(prices)) / mid * 100 if mid else 0
    times_available = all(q["exchange_time"] is not None for q in normalized)
    times = [parse_time(q["exchange_time"]) for q in normalized if q["exchange_time"] is not None]
    skew = int((max(times) - min(times)).total_seconds()) if times_available else None
    delays = [q["delay_seconds"] for q in normalized if q["delay_seconds"] is not None]
    newest_age = max(delays) if len(delays) == len(normalized) else None
    valid_states = all(q["data_state"] in {"realtime", "delayed", "close", "historical"} for q in normalized) and times_available
    if independent < 2:
        status = "not_independent"
    elif spread > tolerance_pct or (skew is not None and skew > max_age_seconds) or (newest_age is not None and newest_age > max_age_seconds) or not valid_states:
        status = "conflict_or_stale"
    else:
        status = "consistent"
    return {"status": status, "independent_sources": independent,
            "price_spread_pct": round(spread, 4), "timestamp_skew_seconds": skew,
            "max_delay_seconds": newest_age, "tolerance_pct": tolerance_pct,
            "allow_high_confidence": status == "consistent",
            "quotes": normalized,
            "note": {"consistent": "来源独立且价格、时间及状态检查通过。",
                     "not_independent": "多个接口指向同一上游来源，不能视为独立交叉验证。",
                     "conflict_or_stale": "价格偏差、时间差、延迟或数据状态未通过检查；禁止高置信度。"}[status]}

# Optional live adapters. These are deliberately opt-in; a provider response is
# not considered verified until its timestamp, market session and upstream are checked.
import os
from datetime import datetime, timezone

class ProviderUnavailable(RuntimeError):
    pass

async def _get_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
    try:
        import httpx
    except ImportError as exc:
        raise ProviderUnavailable('Install httpx to enable live provider adapters') from exc
    async with httpx.AsyncClient(timeout=12.0, headers={'User-Agent':'GlobalMarketRadar/2.3'}) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ProviderUnavailable('Provider returned a non-object response')
        return payload

def _utc_iso(epoch: int | float | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat()

class AShareDataAdapter:
    """Anonymous quote endpoint for CN/HK/US symbols; free tier is ~5-min refreshed.

    CN examples: sh600519, sz000001; HK: hk00700; US: usAAPL.
    Volume is reported in lots for this endpoint, not shares.
    """
    name = 'ashareapi_free'
    base_url = 'https://api.ashareapi.com/v1/quote'
    async def get_quote(self, code: str, symbol: str, market: str, currency: str) -> dict[str, Any]:
        payload = await _get_json(self.base_url, {'code': code})
        if payload.get('ok') is False or payload.get('error'):
            raise ProviderUnavailable(str(payload.get('error') or 'A-Share API rejected request'))
        rows = payload.get('data')
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            raise ProviderUnavailable('No quote rows returned')
        row = rows[0]
        price = row.get('last', row.get('price'))
        if price is None or float(price) <= 0:
            raise ProviderUnavailable('Quote has no valid last price')
        # API provides a session date rather than an exchange timestamp. Do not
        # fabricate intraday time: mark it as session_date_only for downstream gating.
        return {
            'symbol': symbol, 'market': market, 'price': float(price), 'currency': currency,
            'exchange_time': None, 'session_date': row.get('date'),
            'received_at': datetime.now(timezone.utc).isoformat(),
            'source': self.name, 'upstream_source': 'ashareapi_upstream_unverified',
            'data_state': 'timestamp_unverified', 'unit': 'price_per_share',
            'volume': row.get('volume'), 'volume_unit': 'lots' if market == 'CN' else 'provider_defined',
            'amount': row.get('amount'), 'raw_flags': {k: payload[k] for k in ('stale','stale_age_s','degraded','reason','retry_after_s') if k in payload}
        }

class TwelveDataAdapter:
    name = 'twelvedata'
    base_url = 'https://api.twelvedata.com/quote'
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv('TWELVEDATA_API_KEY')
    async def get_quote(self, symbol: str, market: str = 'US', currency: str = 'USD') -> dict[str, Any]:
        if not self.api_key:
            raise ProviderUnavailable('TWELVEDATA_API_KEY is not configured')
        p = await _get_json(self.base_url, {'symbol':symbol,'apikey':self.api_key})
        if p.get('status') == 'error' or p.get('code'):
            raise ProviderUnavailable(str(p.get('message','Twelve Data error')))
        price = p.get('close') or p.get('price')
        if price is None:
            raise ProviderUnavailable('Twelve Data response has no close/price')
        # Quote endpoint time fields can be session-local/date-only; do not infer UTC.
        return {'symbol':symbol,'market':market,'price':float(price),'currency':p.get('currency',currency),
                'exchange_time':None,'session_date':p.get('datetime'),'received_at':datetime.now(timezone.utc).isoformat(),
                'source':self.name,'upstream_source':'twelvedata_exchange_aggregation','data_state':'timestamp_unverified',
                'unit':'price_per_share','raw_status':p.get('status')}

class FinnhubAdapter:
    name = 'finnhub'
    base_url = 'https://finnhub.io/api/v1/quote'
    def __init__(self, api_key: str | None = None):
        self.api_key = api_key or os.getenv('FINNHUB_API_KEY')
    async def get_quote(self, symbol: str, market: str = 'US', currency: str = 'USD') -> dict[str, Any]:
        if not self.api_key:
            raise ProviderUnavailable('FINNHUB_API_KEY is not configured')
        p = await _get_json(self.base_url, {'symbol':symbol,'token':self.api_key})
        if not p.get('t') or not p.get('c'):
            raise ProviderUnavailable('Finnhub returned an empty quote or no timestamp')
        return {'symbol':symbol,'market':market,'price':float(p['c']),'currency':currency,
                'exchange_time':_utc_iso(p['t']),'received_at':datetime.now(timezone.utc).isoformat(),
                'source':self.name,'upstream_source':'finnhub','data_state':'unverified',
                'unit':'price_per_share','open':p.get('o'),'high':p.get('h'),'low':p.get('l'),'previous_close':p.get('pc')}
