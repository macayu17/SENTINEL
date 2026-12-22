import asyncio
import sys
import threading
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from backend.src.api import main as api_main
from backend.src.data.historical import parse_nse_csv
from backend.src.market.simulator import MarketSimulator


def test_imports_nse_quote_history_with_comma_formatted_numbers():
    dataset = parse_nse_csv(
        'DATE,SERIES,OPEN,HIGH,LOW,PREV. CLOSE,LTP,CLOSE,VWAP\n'
        '20-Nov-2026,EQ,"1,369.00","1,383.00","1,356.10","1,375.60","1,377.50","1,377.50","1,366.90"\n'
        '19-Nov-2026,EQ,"1,361.90","1,382.50","1,349.70","1,363.00","1,375.60","1,375.60","1,368.14"\n',
        filename="Quote-Equity-RELIANCE.csv",
        dataset_id="quote",
    )

    assert len(dataset.points) == 2
    assert dataset.symbol == "RELIANCE"
    # NSE lists the newest session first; replay has to start from the oldest.
    assert [point.price for point in dataset.points] == [1375.60, 1377.50]
    assert dataset.start < dataset.end


def test_imports_chart_rows_with_duplicate_headers_and_sparse_price_columns():
    dataset = parse_nse_csv(
        '"DateTime","Pre Open RELIANCEEQN","RELIANCEEQN","Indicative Close RELIANCEEQN","RELIANCEEQN"\n'
        '"2026-11-20 09:00:59",1360,,,\n'
        '"2026-11-20 10:03:59",,1361.9,,\n'
        '"2026-11-20 15:59:39",,,,1377.5\n',
        filename="chart.csv",
        dataset_id="chart",
    )

    assert [point.price for point in dataset.points] == [1360, 1361.9, 1377.5]


def test_historical_replay_keeps_reference_path_and_run_metadata():
    simulator = MarketSimulator([], initial_price=100, duration_seconds=2, historical_prices=[100, 101, 99], historical_dataset_id="demo")
    assert simulator.get_export_snapshot()["run_config"]["historical_replay"] is True
    simulator.running = True
    assert simulator.step()["current_price"] == 101
    assert simulator.step()["current_price"] == 99


VALID_CSV = b"DATE,CLOSE\n19-Nov-2026,100\n20-Nov-2026,101\n"


def test_import_rejects_a_csv_over_the_size_limit(monkeypatch):
    monkeypatch.setattr(api_main, "_historical_datasets", {})
    oversized = VALID_CSV + b"x,1\n" * (api_main.MAX_HISTORICAL_CSV_BYTES // 4)

    response = TestClient(api_main.app).post("/api/historical/import", content=oversized)

    assert response.status_code == 413
    assert "2 MB" in response.json()["detail"]
    assert api_main._historical_datasets == {}


def test_import_keeps_only_the_most_recent_datasets(monkeypatch):
    monkeypatch.setattr(api_main, "_historical_datasets", {})
    client = TestClient(api_main.app)

    ids = [
        client.post("/api/historical/import", content=VALID_CSV).json()["id"]
        for _ in range(api_main.MAX_HISTORICAL_DATASETS + 1)
    ]

    assert list(api_main._historical_datasets) == ids[1:]


def test_server_keeps_responding_while_a_csv_is_parsed(monkeypatch):
    parsing, release = threading.Event(), threading.Event()
    released_in_time = []

    def slow_parse(*args, **kwargs):
        parsing.set()
        released_in_time.append(release.wait(timeout=2))
        raise ValueError("done")

    monkeypatch.setattr(api_main, "parse_nse_csv", slow_parse)

    async def scenario():
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            upload = asyncio.create_task(client.post("/api/historical/import", content=VALID_CSV))
            while not parsing.is_set():
                await asyncio.sleep(0.01)
            health = await client.get("/api/health")
            release.set()
            return health, await upload

    health, upload = asyncio.run(scenario())

    assert released_in_time == [True]
    assert health.status_code == 200
    assert upload.status_code == 422
