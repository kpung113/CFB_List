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
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return int(val)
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


def normalize_prev_player(p):
    if not isinstance(p, dict):
        return None

    first = (p.get("firstName") or p.get("first_name") or "").strip()
    last = (p.get("lastName") or p.get("last_name") or "").strip()
    name = (
        p.get("name")
        or p.get("fullName")
        or p.get("full_name")
        or p.get("displayName")
        or f"{first} {last}"
    ).strip()

    pid = parse_int(
        p.get("id")
        if p.get("id") is not None
        else (p.get("playerId") if p.get("playerId") is not None else p.get("player_id"))
    )
    source_id = parse_int(
        p.get("sourceId")
        if p.get("sourceId") is not None
        else (
            p.get("source_id")
            if p.get("source_id") is not None
            else (p.get("espnId") if p.get("espnId") is not None else p.get("espn_id"))
        )
    )

    if not name and pid is None and source_id is None:
        return None

    return {
        "id": pid,
        "sourceId": source_id,
        "name": name,
        "firstName": first,
        "lastName": last,
        "position": (p.get("position") or "").strip(),
        "jersey": str(p.get("jersey") or "").strip(),
        "startSeason": parse_int(p.get("startSeason") or p.get("start_season")),
        "endSeason": parse_int(p.get("endSeason") or p.get("end_season")),
    }


def extract_prev_rosters_map(prev_data):
    """Handle dict, wrapped dict, player-ID dict, or list shapes for prev_season_rosters.json."""
    raw_map = None
    working = prev_data

    if isinstance(working, dict):
        for key in ("rosters", "teams", "data", "season_rosters", "by_team"):
            val = working.get(key)
            if isinstance(val, dict):
                raw_map = val
                break
            if isinstance(val, list):
                working = val
                break
        if raw_map is None:
            raw_map = working

    if isinstance(raw_map, dict):
        cleaned = {}
        skipped_non_list = 0
        for team, players in raw_map.items():
            if isinstance(players, dict):
                # Support nested {player_id: player_obj} or {players: [...]}
                if isinstance(players.get("players"), list):
                    players = players["players"]
                elif isinstance(players.get("roster"), list):
                    players = players["roster"]
                else:
                    players = list(players.values())
            if not isinstance(players, list):
                skipped_non_list += 1
                continue
            norm_players = [np for np in (normalize_prev_player(p) for p in players) if np]
            if norm_players:
                cleaned[str(team).strip()] = norm_players
        if cleaned:
            if skipped_non_list:
                print(
                    f"Note: skipped {skipped_non_list} non-list top-level entries in prev JSON."
                )
            return cleaned

    if isinstance(working, list):
        grouped = defaultdict(list)
        for item in working:
            if not isinstance(item, dict):
                continue
            nested = (
                item.get("players")
                or item.get("roster")
                or item.get("athletes")
                or item.get("members")
            )
            team = (
                item.get("team")
                or item.get("school")
                or item.get("name")
                or item.get("Team")
                or item.get("teamName")
                or item.get("team_name")
                or ""
            ).strip()
            if isinstance(nested, dict):
                nested = list(nested.values())
            if isinstance(nested, list) and team:
                for p in nested:
                    np = normalize_prev_player(p)
                    if np:
                        grouped[team].append(np)
                continue
            if team:
                np = normalize_prev_player(item)
                if np:
                    grouped[team].append(np)
        if grouped:
            return dict(grouped)

    if isinstance(working, dict):
        info = f"dict keys={list(working.keys())[:10]}"
    elif hasattr(working, "__len__"):
        info = f"type={type(working).__name__}, len={len(working)}"
    else:
        info = f"type={type(working).__name__}"
    raise ValueError(f"Unrecognized structure in prev_season_rosters.json ({info})")


def player_keys(player):
    keys = []
    if player.get("id") is not None:
        keys.append(("id", str(player["id"])))
    if player.get("sourceId") is not None:
        keys.append(("sourceId", str(player["sourceId"])))
    nn = norm_name(
        player.get("name")
        or f"{player.get('firstName', '')} {player.get('lastName', '')}"
    )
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
    if player.get("id") is not None:
        hits = index.get(("id", str(player["id"])), [])
        if hits:
            return "id", hits
    if player.get("sourceId") is not None:
        hits = index.get(("sourceId", str(player["sourceId"])), [])
        if hits:
            return "sourceId", hits
    nn = norm_name(
        player.get("name")
        or f"{player.get('firstName', '')} {player.get('lastName', '')}"
    )
    if nn:
        hits = index.get(("name", nn), [])
        if hits:
            return "name", hits
    return None, []


def main():
    parser = argparse.ArgumentParser(
        description="Build baseline 2027 rosters and transfer diff."
    )
    parser.add_argument("--csv", default="download.csv", help="Path to 2027 roster CSV")
    parser.add_argument(
        "--prev", default="prev_season_rosters.json", help="Path to 2026 baseline JSON"
    )
    parser.add_argument("--rosters-out", default="baseline_2027_rosters.json")
    parser.add_argument("--transfers-out", default="transfers_base.json")
    args = parser.parse_args()

    prev_raw = json.loads(Path(args.prev).read_text(encoding="utf-8"))
    prev_rosters = extract_prev_rosters_map(prev_raw)

    curr_rosters, team_meta, row_count = load_csv_rosters(args.csv)

    prev_player_total = sum(len(v) for v in prev_rosters.values())
    curr_player_total = sum(len(v) for v in curr_rosters.values())
    print(
        f"Loaded prev: {len(prev_rosters)} teams ({prev_player_total} players); "
        f"curr CSV: {len(curr_rosters)} teams ({curr_player_total} players)."
    )

    if prev_player_total == 0 or curr_player_total == 0:
        raise RuntimeError("Empty roster set detected; aborting before writing baseline.")

    prev_index = build_player_index(prev_rosters)
    curr_index = build_player_index(curr_rosters)

    arrivals = []
    departures = []
    matched_same_team = 0
    skipped_blank_prev = 0

    for team, players in curr_rosters.items():
        for p in players:
            method, hits = find_match(p, prev_index)
            if not hits:
                continue
            prev_teams = sorted({t for t, _ in hits if t != team})
            if prev_teams:
                arrivals.append(
                    {
                        "player": p["name"],
                        "id": p["id"],
                        "sourceId": p["sourceId"],
                        "to_team": team,
                        "from_teams": prev_teams,
                        "match_method": method,
                        "startSeason": p["startSeason"],
                    }
                )
            else:
                matched_same_team += 1

    for team, players in prev_rosters.items():
        if not isinstance(players, list):
            continue
        for p in players:
            name = (p.get("name") or "").strip()
            pid = p.get("id")
            sid = p.get("sourceId")
            if not name and pid is None and sid is None:
                skipped_blank_prev += 1
                continue

            method, hits = find_match(p, curr_index)
            curr_teams = sorted({t for t, _ in hits})
            if not curr_teams:
                departures.append(
                    {
                        "player": name,
                        "id": pid,
                        "sourceId": sid,
                        "from_team": team,
                        "to_teams": [],
                        "status": "unmatched_in_2027_csv",
                    }
                )
            elif team not in curr_teams:
                departures.append(
                    {
                        "player": name,
                        "id": pid,
                        "sourceId": sid,
                        "from_team": team,
                        "to_teams": curr_teams,
                        "match_method": method,
                        "status": "transferred",
                    }
                )

    baseline_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_csv": args.csv,
        "csv_rows_read": row_count,
        "team_count": len(curr_rosters),
        "player_count": curr_player_total,
        "team_meta": team_meta,
        "rosters": curr_rosters,
    }
    Path(args.rosters_out).write_text(
        json.dumps(baseline_payload, indent=2), encoding="utf-8"
    )

    transfers_payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "prev_baseline": args.prev,
        "curr_snapshot": args.rosters_out,
        "counts": {
            "prev_teams": len(prev_rosters),
            "prev_players": prev_player_total,
            "curr_teams": len(curr_rosters),
            "curr_players": curr_player_total,
            "matched_same_team": matched_same_team,
            "arrivals_with_prior_team": len(arrivals),
            "departures_total": len(departures),
            "skipped_blank_prev": skipped_blank_prev,
        },
        "arrivals": arrivals,
        "departures": departures,
    }
    Path(args.transfers_out).write_text(
        json.dumps(transfers_payload, indent=2), encoding="utf-8"
    )

    print(
        f"Wrote {args.rosters_out} and {args.transfers_out}: "
        f"{len(arrivals)} arrivals, {len(departures)} departures, "
        f"{matched_same_team} same-team matches."
    )


if __name__ == "__main__":
    main()
