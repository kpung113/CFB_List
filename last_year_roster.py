import json
import os
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API_BASE = "https://api.collegebasketballdata.com"
OUT_FILE = "prev_season_rosters.json"
SEASON = int(os.environ.get("CBBD_SEASON", "2026"))  # ending year: 2026 = 2025-26 season


def fetch_json(path: str, api_key: str, params: dict | None = None):
    url = f"{API_BASE}{path}"
    if params:
        query = urlencode({k: v for k, v in params.items() if v is not None})
        if query:
            url = f"{url}?{query}"

    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "cbbd-roster-seeder/1.0",
        },
    )
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    api_key = os.environ.get("CBBD_API_KEY", "").strip()
    if not api_key:
        print("Error: CBBD_API_KEY environment variable is not set.", file=sys.stderr)
        return 1

    teams = fetch_json("/teams", api_key)
    if not isinstance(teams, list):
        print("Error: Unexpected /teams response format.", file=sys.stderr)
        return 1

    rosters_by_team = {}
    for idx, team in enumerate(teams, start=1):
        school = team.get("school") or team.get("name")
        if not school:
            continue
        try:
            roster = fetch_json("/teams/roster", api_key, {"season": SEASON, "team": school})
            rosters_by_team[school] = roster
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            rosters_by_team[school] = {"error": str(exc)}

        if idx % 25 == 0:
            print(f"Fetched {idx}/{len(teams)} teams...")
        time.sleep(0.05)

    payload = {
        "season": SEASON,
        "team_count": len(rosters_by_team),
        "rosters": rosters_by_team,
    }

    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)

    print(f"Wrote {OUT_FILE} with {len(rosters_by_team)} teams.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
