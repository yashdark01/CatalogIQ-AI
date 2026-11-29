"""Phase 3 benchmark: chunked CSV parsing + validation throughput for large datasets."""
from __future__ import annotations

import io
import time

from app.services.parser import read_batches
from app.services.validation import validate_and_normalise_row


def run_benchmark(num_rows: int = 5000, batch_size: int = 500) -> dict[str, float]:
    buf = io.StringIO()
    buf.write("supplier_sku,title,brand,price,currency,barcode,description\n")
    for i in range(num_rows):
        buf.write(
            f"SKU-{i:05d},Wireless Ergonomic Mouse {i},Logitech,49.99,USD,0123456{i:06d},8000 DPI sensor\n"
        )
    payload = buf.getvalue().encode("utf-8")

    t0 = time.perf_counter()
    processed = 0
    for batch in read_batches(payload, "benchmark.csv", batch_size=batch_size):
        for _, raw_row in batch:
            validate_and_normalise_row(raw_row, {})
            processed += 1
    elapsed = time.perf_counter() - t0
    rps = round(processed / max(elapsed, 1e-6), 1)
    return {"rows": processed, "elapsed_sec": round(elapsed, 4), "rows_per_sec": rps}


if __name__ == "__main__":
    res = run_benchmark()
    print(f"Benchmark: {res['rows']} rows in {res['elapsed_sec']}s ({res['rows_per_sec']} rows/sec)")
