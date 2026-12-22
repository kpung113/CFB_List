#!/usr/bin/env python3
"""bball_final_score: Compute post-game True Game Score from ESPN /summary data."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import time
from typing import Any
from urllib.request import Request, urlopen

SCORER_NAME = "bball_final_score"
MAJOR_CONFERENCE_IDS = {"1", "4", "7", "8"}  # ACC, Big 12, Big Ten, SEC
SEC_CONFERENCE_IDS = {"8", "23"}  # ESPN occasionally surfaces SEC as 8 or 23

SPORT_SLUGS = {
    "mbb": "mens-college-basketball",
    "wbb": "womens-college-basketball",
}


def fetch_json(url: str, timeout: int = 20) -> dict[str, Any]:
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (bball_final_score/1.0)"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_clock_seconds(clock_val: Any) -> float:
    """Convert ESPN clock strings like '0:04.2', '12', or {'displayValue': '4:15'} to seconds."""
    if isinstance(clock_val, dict):
        clock_val = clock_val.get("displayValue") or clock_val.get("value") or 0
    if clock_val is None:
        return 9999.0
    if isinstance(clock_val, (int, float)):
        return float(clock_val)
    text = str(clock_val).strip()
    if not text:
        return 9999.0
    if ":" in text:
        parts = text.split(":")
        try:
            mins = int(parts[0])
            secs = float(parts[1])
            return mins * 60.0 + secs
        except ValueError:
            return 9999.0
    match = re.search(r"\d+(?:\.\d+)?", text)
    return float(match.group(0)) if match else 9999.0


def extract_rank(competitor: dict[str, Any]) -> int:
    rank = (
        competitor.get("curatedRank", {}).get("current")
        or competitor.get("rank")
        or 99
    )
    try:
        r = int(rank)
        return r if 1 <= r <= 25 else 99
    except (TypeError, ValueError):
        return 99


def extract_conf_id(competitor: dict[str, Any]) -> str:
    team = competitor.get("team", {})
    return str(
        competitor.get("conferenceId")
        or team.get("conferenceId")
        or (team.get("conference") or {}).get("id")
        or ""
    )


def score_true_game(summary: dict[str, Any], sport: str = "mbb") -> dict[str, Any]:
    is_wbb = sport == "wbb"
    reg_periods = 4 if is_wbb else 2
    final_reg_period = reg_periods

    header_comp = (summary.get("header", {}).get("competitions") or [{}])[0]
    competitors = header_comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), {})
    away = next((c for c in competitors if c.get("homeAway") == "away"), {})

    home_rank = extract_rank(home)
    away_rank = extract_rank(away)
    home_conf = extract_conf_id(home)
    away_conf = extract_conf_id(away)

    home_winner = bool(home.get("winner"))
    away_winner = bool(away.get("winner"))
    if not home_winner and not away_winner:
        hs = int(home.get("score") or 0)
        as_ = int(away.get("score") or 0)
        home_winner = hs >= as_
        away_winner = not home_winner

    winner_side = "home" if home_winner else "away"
    ranked_loser_side = None
    if home_winner and away_rank <= 25:
        ranked_loser_side = "away"
    elif away_winner and home_rank <= 25:
        ranked_loser_side = "home"

    plays = summary.get("plays") or []

    prev_leader: str | None = None
    late_lead_changes = 0
    margins_last_2m: list[int] = []
    any_ot = False

    plays_within_9 = 0
    total_scored_plays = 0

    winner_max_deficit = 0
    clutch_shots_score = 0.0
    clutch_shot_count = 0
    ranked_upset_miss_triggered = False

    final_home_score = int(home.get("score") or 0)
    final_away_score = int(away.get("score") or 0)

    for play in plays:
        period = int((play.get("period") or {}).get("number") or 1)
        if period > reg_periods:
            any_ot = True

        hs = int(play.get("homeScore", final_home_score) or 0)
        aws = int(play.get("awayScore", final_away_score) or 0)
        margin = abs(hs - aws)

        total_scored_plays += 1
        if margin <= 9:
            plays_within_9 += 1

        home_def = max(0, aws - hs)
        away_def = max(0, hs - aws)
        winner_def = home_def if winner_side == "home" else away_def
        winner_max_deficit = max(winner_max_deficit, winner_def)

        clock_sec = parse_clock_seconds(play.get("clock"))
        is_final_segment = (period == final_reg_period) or (period > reg_periods)
        is_late_5m = (period > final_reg_period) or (
            period == final_reg_period and clock_sec <= 300.0
        )
        is_last_2m = (period > final_reg_period) or (
            period == final_reg_period and clock_sec <= 120.0
        )

        # Lead changes (counted only in final 5 min of regulation or OT)
        leader = "home" if hs > aws else ("away" if aws > hs else None)
        if is_late_5m and leader is not None:
            if prev_leader is not None and leader != prev_leader:
                late_lead_changes += 1
            prev_leader = leader

        if is_last_2m:
            margins_last_2m.append(margin)

        # Clutch shots in final 10 seconds while margin <= 3
        scoring_play = bool(play.get("scoringPlay"))
        if is_final_segment and clock_sec <= 10.0 and margin <= 3 and scoring_play:
            clutch_shot_count += 1
            play_text = str(play.get("text") or "").lower()
            is_buzzer = clock_sec <= 0.5 or "buzzer" in play_text
            clutch_shots_score += 1.5 if is_buzzer else 0.9

        # Ranked team trying to avoid an upset misses in final 30s while trailing <= 5
        if ranked_loser_side and is_final_segment and clock_sec <= 30.0:
            team_id = str((play.get("team") or {}).get("id") or "")
            loser_team_id = str(
                ((home if ranked_loser_side == "home" else away).get("team") or {}).get("id") or ""
            )
            loser_margin = (aws - hs) if ranked_loser_side == "home" else (hs - aws)
            play_text = str(play.get("text") or "").lower()
            if (
                team_id
                and team_id == loser_team_id
                and 0 < loser_margin <= 5
                and not scoring_play
                and ("missed" in play_text or "miss" in play_text)
            ):
                ranked_upset_miss_triggered = True

    final_margin = abs(final_home_score - final_away_score)
    min_margin_last_2m = min(margins_last_2m) if margins_last_2m else final_margin
    comp_pct = (plays_within_9 / total_scored_plays) if total_scored_plays > 0 else 0.0

    # 1. Last-2-minute closeness (C_2m)
    if any_ot or min_margin_last_2m <= 2:
        c_2m = 3.6 + (1.0 if final_margin <= 3 else (0.5 if final_margin <= 5 else 0.0))
    elif min_margin_last_2m <= 5:
        c_2m = 3.0 + (0.6 if final_margin <= 5 else 0.0)
    else:
        c_2m = max(0.0, 2.8 - max(0, final_margin - 6) * 0.1) if final_margin <= 20 else 0.0

    # 2. Comeback depth (B_cb)
    if winner_max_deficit < 8:
        b_cb = 0.0
    elif winner_max_deficit < 20:
        b_cb = 1.5 * ((winner_max_deficit - 8) / 12.0)
    else:
        b_cb = 4.5 + min(1.5, (winner_max_deficit - 20) * 0.3)

    # 3. Last-5-minute lead changes (B_lc)
    b_lc = min(1.2, late_lead_changes * 0.3)

    # 4. Crunch-time moments (B_end)
    b_end = min(1.8, clutch_shots_score) + (2.5 if ranked_upset_miss_triggered else 0.0)

    # 5. Prestige tiebreaker (P_tb)
    has_sec = (home_conf in SEC_CONFERENCE_IDS) or (away_conf in SEC_CONFERENCE_IDS)
    both_ranked = home_rank <= 25 and away_rank <= 25
    one_ranked = (home_rank <= 25) or (away_rank <= 25)

    p_tb = 0.0
    if both_ranked:
        p_tb += 0.30
    elif one_ranked:
        p_tb += 0.15
    if has_sec:
        p_tb += 0.10
    if both_ranked and has_sec:
        p_tb += 0.05
    p_tb = min(0.45, p_tb)

    # 6. Blowout dampener factor (D_bo): 0.0 (heavy blowout) to 3.0 (no blowout)
    d_bo = 3.0
    if final_margin >= 20 and winner_max_deficit < 12:
        d_bo -= 1.5
    if final_margin >= 12 and min_margin_last_2m > 5 and not any_ot:
        d_bo -= 1.5
    d_bo = max(0.0, min(3.0, d_bo))

    is_blowout = final_margin >= 20 and not any_ot and min_margin_last_2m > 5

    highlights: list[str] = []
    if is_blowout:
        # 0.0 to 2.9 sliding scale based on percentage of plays within single digits
        true_game_score = round(min(2.9, comp_pct * 2.9), 1)
        ceiling = 2.9
        highlights.append(f"single digits {comp_pct * 100:.0f}% of game")
    else:
        # 3.0 to 10.0 scale for competitive/drama games
        base_score = c_2m + b_cb + b_lc + b_end + p_tb
        damp_factor = 0.25 + 0.75 * (d_bo / 3.0)
        raw_score = base_score * damp_factor

        has_big_drama = (
            any_ot
            or ranked_upset_miss_triggered
            or clutch_shot_count >= 2
            or winner_max_deficit >= 15
        )
        stayed_close_last_2m = any_ot or (min_margin_last_2m <= 5)
        if has_big_drama:
            ceiling = 10.0
        elif stayed_close_last_2m:
            ceiling = 8.9
        else:
            ceiling = 8.0

        true_game_score = round(min(ceiling, max(3.0, raw_score)), 1)

        if any_ot:
            highlights.append("OT")
        if winner_max_deficit >= 15:
            highlights.append(f"{winner_max_deficit}-pt comeback")
        if late_lead_changes >= 3:
            highlights.append(f"{late_lead_changes} late lead changes")
        if clutch_shot_count:
            highlights.append(f"{clutch_shot_count} final-10s clutch shot(s)")
        if ranked_upset_miss_triggered:
            highlights.append("ranked upset survival miss")
        if d_bo < 3.0:
            highlights.append(f"blowout dampener ({d_bo:.1f}/3.0)")

    return {
        "trueGameScore": true_game_score,
        "ceilingApplied": ceiling,
        "breakdown": {
            "c_2m": round(c_2m, 2),
            "b_cb": round(b_cb, 2),
            "b_lc": round(b_lc, 2),
            "b_end": round(b_end, 2),
            "p_tb": round(p_tb, 2),
            "d_bo": round(d_bo, 2),
        },
        "metrics": {
            "finalMargin": final_margin,
            "minMarginLast2m": min_margin_last_2m,
            "winnerMaxDeficit": winner_max_deficit,
            "lateLeadChanges": late_lead_changes,
            "anyOvertime": any_ot,
            "rankedUpsetMiss": ranked_upset_miss_triggered,
            "pctWithin9": round(comp_pct, 3),
        },
        "highlights": highlights,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="bball_final_score: score finished CBB games.")
    parser.add_argument("--sport", choices=["mbb", "wbb"], default="mbb")
    parser.add_argument("--date", help="YYYYMMDD (defaults to yesterday in local time)")
    parser.add_argument("--sleep", type=float, default=0.75, help="Delay between /summary calls")
    parser.add_argument("--out", default="bball_final_score.json", help="Output JSON path")
    args = parser.parse_args()

    if args.date:
        date_str = args.date
    else:
        yesterday = dt.date.today() - dt.timedelta(days=1)
        date_str = yesterday.strftime("%Y%m%d")

    slug = SPORT_SLUGS[args.sport]
    board_url = (
        f"https://site.api.espn.com/apis/site/v2/sports/basketball/{slug}/scoreboard"
        f"?groups=50&limit=600&dates={date_str}"
    )
    board = fetch_json(board_url)

    results: list[dict[str, Any]] = []
    for event in board.get("events") or []:
        state = ((event.get("status") or {}).get("type") or {}).get("state")
        if state != "post":
            continue

        event_id = str(event.get("id"))
        summary_url = (
            f"https://site.api.espn.com/apis/site/v2/sports/basketball/{slug}/summary"
            f"?event={event_id}"
        )
        try:
            summary = fetch_json(summary_url)
            scored = score_true_game(summary, sport=args.sport)
        except Exception as exc:
            results.append({"eventId": event_id, "error": str(exc)})
            continue

        comp = (event.get("competitions") or [{}])[0]
        competitors = comp.get("competitors") or []
        home = next((c for c in competitors if c.get("homeAway") == "home"), {})
        away = next((c for c in competitors if c.get("homeAway") == "away"), {})

        results.append(
            {
                "eventId": event_id,
                "date": date_str,
                "sport": args.sport,
                "matchup": (
                    f"{away.get('team', {}).get('shortDisplayName', 'Away')} @ "
                    f"{home.get('team', {}).get('shortDisplayName', 'Home')}"
                ),
                "finalScore": f"{away.get('score', '?')}-{home.get('score', '?')}",
                **scored,
            }
        )
        time.sleep(args.sleep)

    results.sort(key=lambda r: r.get("trueGameScore", -1), reverse=True)

    payload = {
        "scorer": SCORER_NAME,
        "sport": args.sport,
        "date": date_str,
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "games": results,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print(f"[{SCORER_NAME}] Wrote {len(results)} finished games to {args.out}")
    for g in results[:10]:
        if "error" in g:
            continue
        tags = ", ".join(g["highlights"]) if g["highlights"] else "standard finish"
        print(f"  {g['trueGameScore']:4.1f} | {g['matchup']} ({g['finalScore']}) — {tags}")


if __name__ == "__main__":
    main()
