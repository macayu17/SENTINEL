import gzip
import json

import numpy as np

from backend.src.data.upstox_depth import read_recording, second_by_second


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
