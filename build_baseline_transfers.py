#!/usr/bin/env python3
"""Build baseline 2027 rosters and initial transfer diff from download.csv."""

import argparse
import csv
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def parse_int(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in {"null", "none", "nan"}:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def norm_name(name):
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    return " ".join(s.split())


def load_csv_rosters(csv_path):
    rosters = defaultdict(list)
    team_meta = {}
    row_count = 0

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            row_count += 1
            team = (row.get("Team") or "").strip()
            if not team:
                continue

            conf = (row.get("Conference") or "").strip()
            team_id = parse_int(row.get("TeamId"))
            team_source_id = parse_int(row.get("TeamSourceId"))
            season = parse_int(row.get("Season")) or 2027

            if team not in team_meta:
                team_meta[team] = {
                    "team": team,
                    "team_id": team_id,
                    "team_source_id": team_source_id,
                    "conference": conf,
                    "season": season,
                }

            player = {
                "id": parse_int(row.get("Id")),
                "sourceId": parse_int(row.get("Sourceid")),
                "name": (row.get("Name") or "").strip(),
                "firstName": (row.get("FirstName") or "").strip(),
                "lastName": (row.get("LastName") or "").strip(),
                "jersey": (row.get("Jersey") or "").strip(),
                "position": (row.get("Position") or "").strip(),
                "height": parse_int(row.get("Height")),
                "weight": parse_int(row.get("Weight")),
                "hometownCity": (row.get("HometownCity") or "").strip(),
                "hometownState": (row.get("HometownState") or "").strip(),
                "hometownCountry": (row.get("HometownCountry") or "").strip(),
                "startSeason": parse_int(row.get("StartSeason")),
                "endSeason": parse_int(row.get("EndSeason")),
            }
            rosters[team].append(player)

    return dict(rosters), team_meta, row_count


def extract_prev_rosters_map(prev_data):
    """Handle common JSON shapes for prev_season_rosters.json."""
    if isinstance(prev_data, dict):
        if isinstance(prev_data.get("rosters"), dict):
            return prev_data["rosters"]
        # Fallback if top-level dict maps team -> list of players
        if prev_data and all(isinstance(v, list) for v in prev_data.values()):
            return prev_data
    raise ValueError("Unrecognized structure in prev_season_rosters.json")


def player_keys(player):
    keys = []
    if player.get("id") is not None:
        keys.append(("id", str(player["id"])))
    if player.get("sourceId") is not None:
        keys.append(("sourceId", str(player["sourceId"])))
    nn = norm_name(player.get("name") or f"{player.get('firstName', '')} {player.get('lastName', '')}")
    if nn:
        keys.append(("name", nn))
    return keys


def build_player_index(rosters_by_team):
    """Map (kind, value) -> list of (team, player)."""
    idx = defaultdict(list)
    for team, players in rosters_by_team.items():
        if not isinstance(players, list):
            continue
        for p in players:
            for k in player_keys(p):
                idx[k].append((team, p))
    return idx


def find_match(player, index):
    # 1. Exact CBBD id
    if player.get("id") is not None:
        hits = index.get(("id", str(player["id"])), [])
        if hits:
            return "id", hits
    # 2. SourceId (e.g. ESPN id)
    if player.get("sourceId") is not None:
        hits = index.get(("sourceId", str(player["sourceId"])), [])
        if hits:
            return "sourceId", hits
    # 3. Normalized name fallback
    nn = norm_name(player.get("name") or f"{player.get('firstName', '')} {player.get('lastName', '')}")
    if nn:
        hits = index.get(("name", nn), [])
        if hits:
            return "name", hits
    return None, []


def main():
    parser = argparse.ArgumentParser(description="Build baseline 2027 rosters and transfer diff.")
    parser.add_argument("--csv", default="download.csv", help="Path to 2027 roster CSV")
    parser.add_argument("--prev", default="prev_season_rosters.json", help="Path to 2026 baseline JSON")
    parser.add_argument("--rosters-out", default="baseline_2027_rosters.json")
    parser.add_argument("--transfers-out", default="transfers_base.json")
    args = parser.parse_args()

    prev_raw = json.loads(Path(args.prev).read_text(encoding="utf-8"))
    prev_rosters = extract_prev_rosters_map(prev_raw)

    curr_rosters, team_meta, row_count = load_csv_rosters(args.csv)

    prev_index = build_player_index(prev_rosters)
    curr_index = build_player_index(curr_rosters)

    arrivals = []
    departures = []
    matched_same_team = 0

    # Check 2027 players for prior-team matches (incoming transfers)
    for team, players in curr_rosters.items():
        for p in players:
            method, hits = find_match(p, prev_index)
            if not hits:
                continue
            prev_teams = sorted({t for t, _ in hits if t != team})
            if prev_teams:
                arrivals.append({
                    "player": p["name"],
                    "id": p["id"],
                    "sourceId": p["sourceId"],
                    "to_team": team,
                    "from_teams": prev_teams,
                    "match_method": method,
                    "startSeason": p["startSeason"],
                })
            else:
                matched_same_team += 1

    # Check 2026 players for missing/moved entries (outgoing departures)
    for team, players in prev_rosters.items():
        if not isinstance(players, list):
            continue
        for p in players:
            method, hits = find_match(p, curr_index)
            curr_teams = sorted({t for t, _ in hits})
            if not curr_teams:
                departures.append({
                    "player": p.get("name", ""),
                    "id": p.get("id"),
                    "sourceId": p.get("sourceId"),
                    "from_team": team,
                    "to_teams": [],
                    "status": "unmatched_in_2027_csv",
                })
            elif team not in curr_teams:
                departures.append({
                    "player": p.get("name", ""),
                    "id": p.get("id"),
                    "sourceId": p.get("sourceId"),
                    "from_team": team,
                    "to_teams": curr_teams,
                    "match_method": method,
                    "status": "transferred",
                })

    baseline_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_csv": args.csv,
        "csv_rows_read": row_count,
        "team_count": len(curr_rosters),
        "team_meta": team_meta,
        "rosters": curr_rosters,
    }
    Path(args.rosters_out).write_text(json.dumps(baseline_payload, indent=2), encoding="utf-8")

    transfers_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "prev_baseline": args.prev,
        "curr_snapshot": args.rosters_out,
        "counts": {
            "prev_teams": len(prev_rosters),
            "curr_teams": len(curr_rosters),
            "matched_same_team": matched_same_team,
            "arrivals_with_prior_team": len(arrivals),
            "departures_total": len(departures),
        },
        "arrivals": arrivals,
        "departures": departures,
    }
    Path(args.transfers_out).write_text(json.dumps(transfers_payload, indent=2), encoding="utf-8")

    print(
        f"Wrote {args.rosters_out} ({len(curr_rosters)} teams, {row_count} rows) "
        f"and {args.transfers_out} ({len(arrivals)} arrivals, {len(departures)} departures)."
    )


if __name__ == "__main__":
    main()
