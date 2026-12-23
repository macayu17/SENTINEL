import gzip
import json

import httpx
import numpy as np
import pytest

from backend.scripts.record_upstox_depth import HourlyGzipWriter
from backend.src.data.upstox_depth import (
    UpstoxDepthError,
    fetch_nse_equities,
    normalize_v3_stream_message,
    read_recording,
    second_by_second,
    select_daily_equities,
)


def _row(second, bid=100.0, ask=100.1, last=100.1, volume=1_000, size=10, symbol="SBIN"):
    return {
        "exchange_timestamp_ms": int(second * 1_000), "symbol": symbol, "last_price": last, "volume": volume,
        "bids": [{"price": round(bid - i * 0.05, 2), "quantity": size} for i in range(5)],
        "asks": [{"price": round(ask + i * 0.05, 2), "quantity": size} for i in range(5)],
    }


def test_recording_is_read_per_stock_even_when_it_was_cut_off(tmp_path):
    path = tmp_path / "upstox_full_10.jsonl.gz"
    lines = "".join(json.dumps(_row(s, symbol=n)) + "\n" for s in range(1_000) for n in ("SBIN", "ITC"))
    path.write_bytes(gzip.compress(lines.encode())[:-40])  # the recorder was stopped mid-write

    books = read_recording(path)

    assert set(books) == {"SBIN", "ITC"}
    assert len(books["SBIN"]) > 500


def test_books_become_one_observation_a_second_with_the_last_book_carried_forward(tmp_path):
    path = tmp_path / "a.jsonl.gz"
    rows = [_row(100), _row(101, volume=1_300, last=100.1), _row(104.5, volume=1_400, last=100.0, size=20), _row(106)]
    path.write_bytes(gzip.compress("".join(json.dumps(r) + "\n" for r in rows).encode()))

    book = second_by_second(read_recording(path)["SBIN"])

    assert len(book) == 7  # 100 .. 106
    assert np.isclose(book[0].spread, 0.1) and np.isclose(book[0].mid, 100.05)
    assert [o.bid_depth for o in book] == [50, 50, 50, 50, 50, 100, 50]
    # 300 shares bought at the ask at second 101, then 100 sold at the bid at 104.5.
    assert [o.signed_volume_10s for o in book] == [0, 300, 300, 300, 300, 200, 200]
    assert len(book[0].bid_levels) == 5


def _feed(**quote):
    """One decoded Upstox V3 "full" message. The feed leaves out any field that is zero."""
    levels = [{"bidQ": "50", "bidP": 100.0 - i / 10, "askQ": "40", "askP": 100.1 + i / 10} for i in range(5)]
    book = {
        "ltpc": {"ltp": 100.1, "ltt": "1786592738878", "ltq": "4", "cp": 99.0},
        "marketLevel": {"bidAskQuote": levels}, "vtt": "10404", "tbq": 84309.0, "tsq": 110932.0, **quote,
    }
    return {"type": "live_feed", "currentTs": "1786592739172", "feeds": {"NSE_EQ|A": {"fullFeed": {"marketFF": book}}}}


STOCK = {"NSE_EQ|A": {"instrument_key": "NSE_EQ|A", "symbol": "SBIN", "name": "STATE BANK OF INDIA"}}


def test_a_streamed_book_is_recorded_in_the_form_training_reads(tmp_path):
    rows, skipped = normalize_v3_stream_message(_feed(), instrument_metadata=STOCK)
    writer = HourlyGzipWriter(tmp_path)
    writer.write(rows)
    writer.close()

    assert skipped == {}
    assert rows[0]["exchange_timestamp_ms"] == 1786592739172 and rows[0]["last_trade_timestamp_ms"] == 1786592738878
    assert (rows[0]["best_bid"], rows[0]["best_ask"], rows[0]["volume"]) == (100.0, 100.1, 10404.0)
    book = read_recording(next(tmp_path.rglob("*.jsonl.gz")))["SBIN"]
    assert book.shape == (1, 23) and list(book[0, 8:13]) == [50] * 5


def test_messages_without_a_usable_book_are_skipped_not_fatal():
    status = {"type": "market_info", "currentTs": "1786592739172", "marketInfo": {}}
    assert normalize_v3_stream_message(status, instrument_metadata=STOCK) == ([], {})

    one_sided = _feed(marketLevel={"bidAskQuote": [{"bidQ": "50", "bidP": 100.0}]})
    rows, skipped = normalize_v3_stream_message(one_sided, instrument_metadata=STOCK)
    assert rows == [] and "missing bid or ask" in skipped["NSE_EQ|A"]

    assert normalize_v3_stream_message(_feed(), instrument_metadata={})[1] == {"NSE_EQ|A": "not in today's universe"}


def test_the_daily_universe_is_ordinary_shares_and_rotates_by_date():
    share = lambda n, **k: {"segment": "NSE_EQ", "instrument_type": "EQ", "security_type": "NORMAL",
                            "instrument_key": f"NSE_EQ|{n}", "trading_symbol": f"S{n}", "name": f"Stock {n}", **k}
    listed = [share(n) for n in range(30)] + [share(90, instrument_type="SG"), share(91, security_type="SME"), share(92, segment="NSE_FO")]
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=gzip.compress(json.dumps(listed).encode()))))

    available = fetch_nse_equities(client)

    assert [row["symbol"] for row in available] == [f"S{n}" for n in range(30)]
    today = select_daily_equities(available, "2026-12-23", limit=10)
    assert len({row["instrument_key"] for row in today}) == 10
    assert today == select_daily_equities(available, "2026-12-23", limit=10)  # a restart keeps the same stocks
    assert today != select_daily_equities(available, "2026-12-24", limit=10)
    assert len(select_daily_equities(available, "2026-12-23", limit=500)) == 30


def test_a_failed_instrument_download_is_reported_plainly():
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    with pytest.raises(UpstoxDepthError, match="instrument list"):
        fetch_nse_equities(client)
