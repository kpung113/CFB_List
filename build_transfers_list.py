#!/usr/bin/env python3
"""Match prev_season_rosters.json against baseline_2027_rosters.json to build transfers_players.json."""

import argparse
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


def load_prev_rosters(prev_path):
    data = json.loads(Path(prev_path).read_text(encoding="utf-8"))
    raw_rosters = data.get("rosters") if isinstance(data, dict) else None
    if not isinstance(raw_rosters, dict):
        raise ValueError("Expected top-level 'rosters' dict in prev_season_rosters.json")

    rosters = {}
    conf_map = {}

    for team, entries in raw_rosters.items():
        team_name = str(team).strip()
        raw_players = []
        conf = ""

        if isinstance(entries, list):
            for item in entries:
                if isinstance(item, dict) and isinstance(item.get("players"), list):
                    conf = conf or (item.get("conference") or "").strip()
                    raw_players.extend(item["players"])
                elif isinstance(item, dict):
                    raw_players.append(item)
        elif isinstance(entries, dict) and isinstance(entries.get("players"), list):
            conf = (entries.get("conference") or "").strip()
            raw_players.extend(entries["players"])

        players = []
        for p in raw_players:
            if not isinstance(p, dict):
                continue
            first = (p.get("firstName") or "").strip()
            last = (p.get("lastName") or "").strip()
            name = (p.get("name") or f"{first} {last}").strip()
            pid = parse_int(p.get("id"))
            sid = parse_int(p.get("sourceId"))
            if not name and pid is None and sid is None:
                continue
            players.append({
                "id": pid,
                "sourceId": sid,
                "name": name,
                "position": (p.get("position") or "").strip(),
                "jersey": str(p.get("jersey") or "").strip(),
                "startSeason": parse_int(p.get("startSeason")),
                "endSeason": parse_int(p.get("endSeason")),
            })

        if players:
            rosters[team_name] = players
            conf_map[team_name] = conf

    return rosters, conf_map


def load_curr_rosters(curr_path):
    data = json.loads(Path(curr_path).read_text(encoding="utf-8"))
    rosters = data.get("rosters") if isinstance(data, dict) else None
    team_meta = data.get("team_meta") if isinstance(data, dict) else {}
    if not isinstance(rosters, dict):
        raise ValueError("Expected 'rosters' dict in baseline_2027_rosters.json")
    return rosters, team_meta if isinstance(team_meta, dict) else {}


def player_keys(p):
    keys = []
    if p.get("id") is not None:
        keys.append(("id", str(p["id"])))
    if p.get("sourceId") is not None:
        keys.append(("sourceId", str(p["sourceId"])))
    nn = norm_name(p.get("name"))
    if nn:
        keys.append(("name", nn))
    return keys


def build_index(rosters_by_team):
    idx = defaultdict(list)
    for team, players in rosters_by_team.items():
        for p in players:
            for k in player_keys(p):
                idx[k].append((team, p))
    return idx


def find_match(p, index):
    if p.get("id") is not None:
        hits = index.get(("id", str(p["id"])), [])
        if hits:
            return "id", hits
    if p.get("sourceId") is not None:
        hits = index.get(("sourceId", str(p["sourceId"])), [])
        if hits:
            return "sourceId", hits
    nn = norm_name(p.get("name"))
    if nn:
        hits = index.get(("name", nn), [])
        if hits:
            return "name", hits
    return None, []


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prev", default="prev_season_rosters.json")
    parser.add_argument("--curr", default="baseline_2027_rosters.json")
    parser.add_argument("--out", default="transfers_players.json")
    args = parser.parse_args()

    prev_rosters, prev_conf = load_prev_rosters(args.prev)
    curr_rosters, curr_meta = load_curr_rosters(args.curr)

    prev_index = build_index(prev_rosters)
    curr_index = build_index(curr_rosters)

    transfers = []
    unmatched_departures = []
    seen_transfers = set()
    staying_count = 0

    # Primary pass: 2027 players who appeared on a different team in 2026
    for to_team, players in curr_rosters.items():
        to_conf = (curr_meta.get(to_team) or {}).get("conference", "")
        for p in players:
            method, hits = find_match(p, prev_index)
            if not hits:
                continue
            from_teams = sorted({t for t, _ in hits if t != to_team})
            if not from_teams:
                staying_count += 1
                continue

            pid = parse_int(p.get("id"))
            sid = parse_int(p.get("sourceId"))
            name = (p.get("name") or "").strip()
            dedupe_key = (
                pid if pid is not None else (sid if sid is not None else norm_name(name)),
                tuple(from_teams),
                to_team,
            )
            if dedupe_key in seen_transfers:
                continue
            seen_transfers.add(dedupe_key)

            transfers.append({
                "player": name,
                "id": pid,
                "sourceId": sid,
                "position": (p.get("position") or "").strip(),
                "from_teams": from_teams,
                "from_conferences": sorted({prev_conf.get(t, "") for t in from_teams if prev_conf.get(t, "")}),
                "to_team": to_team,
                "to_conference": to_conf,
                "match_method": method,
                "startSeason": parse_int(p.get("startSeason")),
                "status": "transferred",
            })

    # Secondary pass: 2026 players missing from 2027 snapshot (graduated, pro, or untracked)
    for from_team, players in prev_rosters.items():
        for p in players:
            _, hits = find_match(p, curr_index)
            if not hits:
                unmatched_departures.append({
                    "player": p["name"],
                    "id": p["id"],
                    "sourceId": p["sourceId"],
                    "position": p["position"],
                    "from_team": from_team,
                    "from_conference": prev_conf.get(from_team, ""),
                    "status": "unmatched_in_2027",
                })

    transfers.sort(key=lambda r: (r["to_team"], r["player"]))

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "prev_source": args.prev,
        "curr_source": args.curr,
        "counts": {
            "transfers": len(transfers),
            "staying_same_team": staying_count,
            "unmatched_departures": len(unmatched_departures),
        },
        "transfers": transfers,
        "unmatched_departures": unmatched_departures,
    }
    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote {args.out}: {len(transfers)} transfers, {len(unmatched_departures)} unmatched departures.")


if __name__ == "__main__":
    main()
