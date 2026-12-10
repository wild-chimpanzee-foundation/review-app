"""CSV decoding shared by import entry points."""

from __future__ import annotations

import csv
import io
from typing import BinaryIO

import pandas as pd


def read_upload_csv(content: bytes | BinaryIO) -> pd.DataFrame:
    """Read an uploaded delimited file with the same fallbacks used by the desktop UI."""
    source = io.BytesIO(content) if isinstance(content, bytes) else content
    for encoding in ("utf-8-sig", "latin-1"):
        for quoting in (csv.QUOTE_MINIMAL, csv.QUOTE_NONE):
            try:
                source.seek(0)
                return pd.read_csv(
                    source,
                    sep=None,
                    engine="python",
                    encoding=encoding,
                    quoting=quoting,
                )
            except UnicodeDecodeError:
                break
            except Exception:
                continue
    raise ValueError("Could not parse file — try saving as UTF-8 CSV")
