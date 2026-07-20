#!/usr/bin/env python3
"""Crypto price & chart analysis via Binance (primary) or Upbit (fallback).

Fetches live ticker + daily candlesticks for a set of tokens, computes basic
technical indicators (moving averages, RSI, high/low range, period returns) and
prints a readable analysis. Standard library only — no external dependencies.

Usage:
    python scripts/crypto_price_analysis.py                 # CFG, ONDO, SYRUP
    python scripts/crypto_price_analysis.py ONDO SYRUP      # custom tokens
    python scripts/crypto_price_analysis.py --source upbit  # force Upbit (KRW)
    python scripts/crypto_price_analysis.py --days 60       # candles to fetch

Notes:
    * Binance geo-blocks some regions (HTTP 403/451). Use --source upbit there.
    * Upbit trades in KRW; Binance quotes in USDT. Values are labelled per source.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
import urllib.error
from datetime import datetime, timezone

DEFAULT_TOKENS = ["CFG", "ONDO", "SYRUP"]
HTTP_TIMEOUT = 15


# --------------------------------------------------------------------------- #
# HTTP helper
# --------------------------------------------------------------------------- #
def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "om1-crypto-analysis/1.0"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


# --------------------------------------------------------------------------- #
# Data sources
# --------------------------------------------------------------------------- #
class Binance:
    name = "Binance"
    quote = "USDT"
    unit = "$"
    base = "https://api.binance.com"

    def symbol(self, token: str) -> str:
        return f"{token.upper()}USDT"

    def ticker(self, token: str) -> dict:
        d = _get_json(f"{self.base}/api/v3/ticker/24hr?symbol={self.symbol(token)}")
        return {
            "last": float(d["lastPrice"]),
            "change_pct_24h": float(d["priceChangePercent"]),
            "high_24h": float(d["highPrice"]),
            "low_24h": float(d["lowPrice"]),
            "quote_volume": float(d["quoteVolume"]),
        }

    def closes(self, token: str, days: int) -> list[tuple[int, float]]:
        rows = _get_json(
            f"{self.base}/api/v3/klines?symbol={self.symbol(token)}&interval=1d&limit={days}"
        )
        # kline: [openTime, open, high, low, close, volume, ...]
        return [(int(r[0]), float(r[4])) for r in rows]


class Upbit:
    name = "Upbit"
    quote = "KRW"
    unit = "₩"
    base = "https://api.upbit.com"

    def market(self, token: str) -> str:
        return f"KRW-{token.upper()}"

    def ticker(self, token: str) -> dict:
        d = _get_json(f"{self.base}/v1/ticker?markets={self.market(token)}")[0]
        return {
            "last": float(d["trade_price"]),
            "change_pct_24h": float(d["signed_change_rate"]) * 100,
            "high_24h": float(d["high_price"]),
            "low_24h": float(d["low_price"]),
            "quote_volume": float(d["acc_trade_price_24h"]),
        }

    def closes(self, token: str, days: int) -> list[tuple[int, float]]:
        rows = _get_json(
            f"{self.base}/v1/candles/days?market={self.market(token)}&count={days}"
        )
        rows = list(reversed(rows))  # Upbit returns newest-first
        out = []
        for r in rows:
            ts = int(
                datetime.fromisoformat(r["candle_date_time_utc"])
                .replace(tzinfo=timezone.utc)
                .timestamp()
                * 1000
            )
            out.append((ts, float(r["trade_price"])))
        return out


SOURCES = {"binance": Binance, "upbit": Upbit}


# --------------------------------------------------------------------------- #
# Indicators
# --------------------------------------------------------------------------- #
def sma(values: list[float], period: int):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def rsi(closes: list[float], period: int = 14):
    if len(closes) < period + 1:
        return None
    gains = losses = 0.0
    for i in range(-period, 0):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / period
    avg_loss = losses / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def pct_return(closes: list[float], days_back: int):
    if len(closes) <= days_back:
        return None
    old = closes[-1 - days_back]
    if old == 0:
        return None
    return (closes[-1] / old - 1) * 100


def trend_label(price, ma_short, ma_long):
    if ma_short is None or ma_long is None:
        return "판단불가(데이터부족)"
    if price > ma_short > ma_long:
        return "상승추세 (정배열)"
    if price < ma_short < ma_long:
        return "하락추세 (역배열)"
    return "혼조/횡보"


def fmt(unit, v):
    if v is None:
        return "N/A"
    if v >= 1000:
        return f"{unit}{v:,.0f}"
    if v >= 1:
        return f"{unit}{v:,.3f}"
    return f"{unit}{v:.5f}"


def signed(v, suffix="%"):
    if v is None:
        return "N/A"
    return f"{'+' if v >= 0 else ''}{v:.2f}{suffix}"


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #
def analyze_token(src, token: str, days: int) -> None:
    unit = src.unit
    try:
        tk = src.ticker(token)
        candles = src.closes(token, days)
    except urllib.error.HTTPError as e:
        detail = "지역차단(geo-block)일 수 있음 — --source upbit 시도" if e.code in (403, 451) else ""
        print(f"  ⚠️  {token}: HTTP {e.code} 오류. {detail}")
        return
    except urllib.error.URLError as e:
        msg = str(e)
        hint = "지역차단/정책차단(403·451)일 수 있음 — --source upbit 또는 다른 네트워크에서 실행" \
            if ("403" in msg or "451" in msg or "Forbidden" in msg) else "네트워크/DNS 확인"
        print(f"  ⚠️  {token}: 연결 실패 ({msg}) — {hint}")
        return
    except (KeyError, IndexError, ValueError) as e:
        print(f"  ⚠️  {token}: 응답 파싱 실패 ({type(e).__name__}: {e}) — 심볼이 없을 수 있음")
        return

    closes = [c for _, c in candles]
    price = tk["last"]
    ma7, ma25, ma99 = sma(closes, 7), sma(closes, 25), sma(closes, 99)
    r = rsi(closes)
    hi = max(closes)
    lo = min(closes)

    print(f"\n{'='*60}")
    print(f"  {token}/{src.quote}   ({src.name})")
    print(f"{'='*60}")
    print(f"  현재가        : {fmt(unit, price)}")
    print(f"  24h 변동      : {signed(tk['change_pct_24h'])}   "
          f"(H {fmt(unit, tk['high_24h'])} / L {fmt(unit, tk['low_24h'])})")
    print(f"  24h 거래대금  : {fmt(unit, tk['quote_volume'])}")
    print(f"  기간 수익률   : 7d {signed(pct_return(closes, 7))} | "
          f"30d {signed(pct_return(closes, 30))} | "
          f"{len(closes)-1}d {signed(pct_return(closes, len(closes)-1))}")
    print(f"  이동평균(종가): MA7 {fmt(unit, ma7)} | MA25 {fmt(unit, ma25)} | MA99 {fmt(unit, ma99)}")
    print(f"  RSI(14)       : {f'{r:.1f}' if r is not None else 'N/A'}"
          f"{'  (과매수>70)' if r and r > 70 else '  (과매도<30)' if r and r < 30 else ''}")
    print(f"  {len(closes)}일 레인지 : {fmt(unit, lo)}  ~  {fmt(unit, hi)}")
    if hi > lo:
        pos = (price - lo) / (hi - lo) * 100
        print(f"  레인지 내 위치: {pos:.0f}%  (0%=기간저점, 100%=기간고점)")
    print(f"  추세 판정     : {trend_label(price, ma25, ma99)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Binance/Upbit 기반 코인 시세·차트 분석")
    ap.add_argument("tokens", nargs="*", default=DEFAULT_TOKENS,
                    help=f"분석할 티커 (기본: {', '.join(DEFAULT_TOKENS)})")
    ap.add_argument("--source", choices=SOURCES.keys(), default="binance",
                    help="데이터 소스 (기본: binance, 지역차단 시 upbit)")
    ap.add_argument("--days", type=int, default=120,
                    help="가져올 일봉 개수 (기본: 120)")
    args = ap.parse_args()

    tokens = args.tokens or DEFAULT_TOKENS
    src = SOURCES[args.source]()

    print(f"\n📊 코인 시세·차트 분석  |  소스: {src.name} ({src.quote})  |  일봉 {args.days}개")
    print(f"    조회 시각(UTC): {datetime.now(timezone.utc):%Y-%m-%d %H:%M}")

    for token in tokens:
        analyze_token(src, token, args.days)

    print(f"\n{'='*60}")
    print("  ⚠️  정보 제공용 시장 분석이며 투자 자문이 아닙니다.")
    print(f"{'='*60}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
