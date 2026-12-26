import json
import os
import tempfile
from datetime import datetime, timezone
import requests

URL = os.environ.get("ESPN_WATCH_URL", "").strip()
OUT_PATH = os.environ.get("ESPN_WATCH_OUT", "espn_watch.json")

HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.espn.com/watch/",
    "Origin": "https://www.espn.com",
}


def main() -> None:
    if not URL:
        raise SystemExit("Set ESPN_WATCH_URL first.")

    resp = requests.get(URL, headers=HEADERS, timeout=(5, 15))
    resp.raise_for_status()
    payload = resp.json()

    buckets = (payload.get("page") or {}).get("buckets")
    if not isinstance(buckets, list):
        raise RuntimeError("Unexpected payload: missing page.buckets")

    wrapped = {
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
        "page": payload["page"],
    }

    out_dir = os.path.dirname(os.path.abspath(OUT_PATH))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=out_dir, delete=False) as tmp:
        json.dump(wrapped, tmp, ensure_ascii=False)
        tmp_path = tmp.name

    os.replace(tmp_path, OUT_PATH)
    print(f"Wrote {len(buckets)} buckets -> {OUT_PATH}")


if __name__ == "__main__":
    main()
