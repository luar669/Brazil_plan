"""Extract an Overture Maps theme for a bounding box straight from the public S3 bucket."""
import os
import time
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as fs
import pyarrow.parquet as pq


def extract(theme: str, typ: str, bbox, out: Path, release: str) -> Path:
    out = Path(out)
    if out.exists():
        print(f"  have {out}")
        return out
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    kw = {"proxy_options": proxy} if proxy else {}
    s3 = fs.S3FileSystem(anonymous=True, region="us-west-2", **kw)
    d = ds.dataset(
        f"overturemaps-us-west-2/release/{release}/theme={theme}/type={typ}/",
        filesystem=s3,
        format="parquet",
    )
    x0, y0, x1, y1 = bbox
    f = (
        (pc.field("bbox", "xmin") > x0)
        & (pc.field("bbox", "xmax") < x1)
        & (pc.field("bbox", "ymin") > y0)
        & (pc.field("bbox", "ymax") < y1)
    )
    t = time.time()
    table = d.to_table(filter=f)
    out.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out)
    print(f"  got  {out} ({table.num_rows} rows, {time.time() - t:.0f}s)")
    return out
