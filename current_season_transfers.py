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

BASE_URL = "https://api.collegebasketballdata.com"  #


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"\b(jr\.?|sr\.?|ii|iii|iv|v)\b", "", name.lower())
    return re.sub(r"[^a-z0-9]+", " ", cleaned).strip()


def normalize_team(team: str) -> str:
    return re.sub(r"\s+", " ", team.strip().lower())


def fetch_json(path: str, params: dict[str, Any] | None = None, api_key: str | None = None) -> Any:
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    url = f"{BASE_URL}{path}{query}"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"  #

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
    Maps normalized player name -> prior team metadata.
    Supports either:
      - {"teams": [{"team": "Duke", "conference": "ACC", "players": [...]}]}
      - [{"team": "Duke", "roster": [...]}]
      - flat list of player dicts with team/school fields
    """
    records: list[tuple[str, dict[str, Any]]] = []

    if isinstance(prior_payload, dict):
        team_entries = prior_payload.get("teams") or prior_payload.get("rosters") or []
        if isinstance(team_entries, dict):
            for team_name, val in team_entries.items():
                players = val.get("players") or val.get("roster") or (val if isinstance(val, list) else [])
                for p in players:
                    records.append((team_name, p))
        elif isinstance(team_entries, list):
            for entry in team_entries:
                team_name = entry.get("team") or entry.get("school") or entry.get("name") or ""
                players = entry.get("players") or entry.get("roster") or []
                for p in players:
                    records.append((team_name, p))
    elif isinstance(prior_payload, list):
        for entry in prior_payload:
            if isinstance(entry, dict) and ("players" in entry or "roster" in entry):
                team_name = entry.get("team") or entry.get("school") or entry.get("name") or ""
                for p in entry.get("players") or entry.get("roster") or []:
                    records.append((team_name, p))
            elif isinstance(entry, dict):
                team_name = entry.get("team") or entry.get("school") or entry.get("previousTeam") or ""
                records.append((team_name, entry))

    prior_map: dict[str, dict[str, str]] = {}
    for team_name, player in records:
        if not isinstance(player, dict):
            continue
        raw_name = (
            player.get("name")
            or player.get("fullName")
            or player.get("player")
            or f"{player.get('firstName', '')} {player.get('lastName', '')}".strip()
        )
        key = normalize_name(raw_name)
        if not key:
            continue
        resolved_team = team_name or player.get("team") or player.get("school") or ""
        if key not in prior_map:
            prior_map[key] = {
                "name": raw_name,
                "team": resolved_team,
                "position": str(player.get("position") or ""),
            }
    return prior_map


def get_top_25_teams(season: int, poll_type: str, api_key: str | None) -> set[str]:
    """
    Pulls latest poll rankings and returns normalized team names ranked <= 25.
    Adjust the endpoint/fields if your API feed uses a different rankings payload.
    """
    rankings = fetch_json("/rankings", {"season": season, "pollType": poll_type}, api_key)  #
    if not isinstance(rankings, list) or not rankings:
        return set()

    # Prefer the latest week/date snapshot if present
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
    teams = fetch_json("/teams", {"season": season}, api_key)  #
    top_25 = get_top_25_teams(season, poll_type, api_key)

    selected: dict[str, dict[str, Any]] = {}
    for t in teams if isinstance(teams, list) else []:
        name = t.get("school") or t.get("team") or t.get("name") or ""
        conf = (t.get("conference") or "").upper()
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
    parser.add
