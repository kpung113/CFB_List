import argparse
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

BASE_URL = "https://api.collegebasketballdata.com"


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"\b(jr\.?|sr\.?|ii|iii|iv|v)\b", "", name.lower())
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip()


def normalize_team(team: str) -> str:
    return re.sub(r"\s+", " ", team.strip().lower())


def extract_player_name(player: dict[str, Any]) -> str:
    return (
        player.get("name")
        or player.get("fullName")
        or f"{player.get('firstName', '')} {player.get('lastName', '')}".strip()
    )


def player_lookup_keys(player: dict[str, Any]) -> list[tuple[str, str]]:
    """Returns ordered (match_type, key) pairs: id -> sourceId -> name."""
    keys: list[tuple[str, str]] = []
    if player.get("id") is not None and str(player["id"]).strip():
        keys.append(("id", f"id:{str(player['id']).strip()}"))
    if player.get("sourceId") is not None and str(player["sourceId"]).strip():
        keys.append(("sourceId", f"src:{str(player['sourceId']).strip()}"))
    norm_name = normalize_name(extract_player_name(player))
    if norm_name:
        keys.append(("name", f"name:{norm_name}"))
    return keys


def fetch_json(path: str, params: dict[str, Any] | None = None, api_key: str | None = None) -> Any:
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    url = f"{BASE_URL}{path}{query}"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"HTTP {exc.code} for {url}") from exc


def extract_prior_player_teams(prior_payload: Any) -> dict[str, dict[str, str]]:
    """
    Maps lookup key -> prior team metadata.
    Primary format: {"rosters": {"Team Name": [{"conference": "UAC", "players": [...]}]}}
    Includes fallback support for list/dict shapes in case of schema variations.
    """
    prior_map: dict[str, dict[str, str]] = {}

    def register_player(team_name: str, conference: str, player: dict[str, Any]) -> None:
        raw_name = extract_player_name(player)
        record = {
            "name": raw_name,
            "team": team_name or str(player.get("team") or player.get("school") or ""),
            "conference": conference,
            "id": str(player["id"]).strip() if player.get("id") is not None else "",
            "sourceId": str(player["sourceId"]).strip() if player.get("sourceId") is not None else "",
        }
        for _, key in player_lookup_keys(player):
            prior_map.setdefault(key, record)

    if isinstance(prior_payload, dict) and isinstance(prior_payload.get("rosters"), dict):
        for team_name, entries in prior_payload["rosters"].items():
            entry_list = entries if isinstance(entries, list) else [entries]
            for entry in entry_list:
                if not isinstance(entry, dict):
                    continue
                conf = str(entry.get("conference") or "")
                for player in entry.get("players") or []:
                    if isinstance(player, dict):
                        register_player(str(team_name), conf, player)
        return prior_map

    # Fallback for alternative JSON shapes
    records: list[tuple[str, str, dict[str, Any]]] = []
    if isinstance(prior_payload, dict):
        team_entries = prior_payload.get("teams") or []
        if isinstance(team_entries, list):
            for entry in team_entries:
                if not isinstance(entry, dict):
                    continue
                team_name = str(entry.get("team") or entry.get("school") or entry.get("name") or "")
                conf = str(entry.get("conference") or "")
                for p in entry.get("players") or entry.get("roster") or []:
                    if isinstance(p, dict):
                        records.append((team_name, conf, p))
    elif isinstance(prior_payload, list):
        for entry in prior_payload:
            if not isinstance(entry, dict):
                continue
            if "players" in entry or "roster" in entry:
                team_name = str(entry.get("team") or entry.get("school") or entry.get("name") or "")
                conf = str(entry.get("conference") or "")
                for p in entry.get("players") or entry.get("roster") or []:
                    if isinstance(p, dict):
                        records.append((team_name, conf, p))
            else:
                team_name = str(entry.get("team") or entry.get("school") or entry.get("previousTeam") or "")
                records.append((team_name, str(entry.get("conference") or ""), entry))

    for team_name, conf, player in records:
        register_player(team_name, conf, player)

    return prior_map


def match_prior_player(
    player: dict[str, Any], prior_map: dict[str, dict[str, str]]
) -> tuple[dict[str, str] | None, str | None]:
    for match_type, key in player_lookup_keys(player):
        if key in prior_map:
            return prior_map[key], match_type
    return None, None


def get_top_25_teams(season: int, poll_type: str, api_key: str | None) -> set[str]:
    rankings = fetch_json("/rankings", {"season": season, "pollType": poll_type}, api_key)
    if not isinstance(rankings, list) or not rankings:
        return set()

    latest = rankings[-1] if isinstance(rankings[-1], dict) else {}
    polls = latest.get("polls") or rankings
    top_25: set[str] = set()

    def scan(obj: Any) -> None:
        if isinstance(obj, dict):
            team = obj.get("school") or obj.get("team") or obj.get("name")
            rank = obj.get("rank")
            if team and isinstance(rank, int) and 1 <= rank <= 25:
                top_25.add(normalize_team(str(team)))
            for v in obj.values():
                scan(v)
        elif isinstance(obj, list):
            for item in obj:
                scan(item)

    scan(polls)
    return top_25


def get_target_teams(season: int, poll_type: str, api_key: str | None) -> list[dict[str, Any]]:
    teams = fetch_json("/teams", {"season": season}, api_key)
    top_25 = get_top_25_teams(season, poll_type, api_key)

    selected: dict[str, dict[str, Any]] = {}
    for t in teams if isinstance(teams, list) else []:
        name = str(t.get("school") or t.get("team") or t.get("name") or "")
        conf = str(t.get("conference") or "").upper()
        norm_name = normalize_team(name)
        is_sec = conf == "SEC"
        is_ranked = norm_name in top_25
        if is_sec or is_ranked:
            selected[norm_name] = {
                "team": name,
                "conference": conf,
                "is_sec": is_sec,
                "is_top_25": is_ranked,
            }
    return sorted(selected.values(), key=lambda x: x["team"])


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch current SEC & Top 25 rosters and detect transfers.")
    parser.add_argument("--season", type=int, default=2027, help="Season year (e.g., 2027 for 2026-27)")
    parser.add_argument("--poll-type", default="ap", help="Poll type for Top 25 filter (default: ap)")
    parser.add_argument("--prior-file", default="previousseasonrosters.json", help="Path to prior season JSON")
    parser.add_argument("--rosters-out", default="current_rosters.json", help="Output path for filtered rosters")
    parser.add_argument("--transfers-out", default="transfers.json", help="Output path for detected transfers")
    args = parser.parse_args()

    api_key = os.getenv("CBBD_API_KEY")
    prior_payload = json.loads(Path(args.prior_file).read_text(encoding="utf-8"))
    prior_map = extract_prior_player_teams(prior_payload)

    target_teams = get_target_teams(args.season, args.poll_type, api_key)
    current_rosters: list[dict[str, Any]] = []
    transfers: list[dict[str, Any]] = []
    match_counts = {"id": 0, "sourceId": 0, "name": 0, "unmatched": 0}

    for team_info in target_teams:
        team_name = team_info["team"]
        roster_data = fetch_json(
            "/teams/roster",
            {"season": args.season, "team": team_name},
            api_key,
        )
        players = roster_data if isinstance(roster_data, list) else roster_data.get("players", [])

        normalized_players = []
        for p in players:
            if not isinstance(p, dict):
                continue
            full_name = extract_player_name(p)
            prior, match_type = match_prior_player(p, prior_map)
            if match_type:
                match_counts[match_type] += 1
            else:
                match_counts["unmatched"] += 1

            prior_team = prior["team"] if prior else None
            is_transfer = bool(prior_team and normalize_team(prior_team) != normalize_team(team_name))

            player_record = {
                "id": p.get("id"),
                "sourceId": p.get("sourceId"),
                "name": full_name,
                "position": p.get("position"),
                "height": p.get("height"),
                "class": p.get("class") or p.get("year"),
                "hometown": p.get("homeCity") or p.get("hometown"),
                "previous_team": prior_team if is_transfer else None,
                "match_type": match_type if is_transfer else None,
                "is_transfer": is_transfer,
            }
            normalized_players.append(player_record)

            if is_transfer:
                transfers.append({
                    "id": p.get("id"),
                    "sourceId": p.get("sourceId"),
                    "player": full_name,
                    "from_team": prior_team,
                    "to_team": team_name,
                    "conference": team_info["conference"],
                    "is_top_25": team_info["is_top_25"],
                    "position": p.get("position"),
                    "match_type": match_type,
                })

        current_rosters.append({
            **team_info,
            "player_count": len(normalized_players),
            "players": normalized_players,
        })

    Path(args.rosters_out).write_text(
        json.dumps({"season": args.season, "teams": current_rosters}, indent=2),
        encoding="utf-8",
    )
    Path(args.transfers_out).write_text(
        json.dumps(
            {
                "season": args.season,
                "prior_file": args.prior_file,
                "match_counts": match_counts,
                "transfer_count": len(transfers),
                "transfers": sorted(transfers, key=lambda x: (x["to_team"], x["player"])),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"Teams processed: {len(current_rosters)} | Transfers found: {len(transfers)} | "
        f"Matches: {match_counts}"
    )


if __name__ == "__main__":
    main()
