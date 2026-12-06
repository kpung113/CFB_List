function calculateLivePriorityScore(g, currentSport = 'mbb') {
  const comp = g.rawEvent?.competitions?.[0];
  const home = comp?.competitors?.find(c => c.homeAway === 'home');
  const away = comp?.competitors?.find(c => c.homeAway === 'away');

  const hRnk = getRankedNumber(home);
  const aRnk = getRankedNumber(away);
  const homeConf = getTeamConferenceId(home);
  const awayConf = getTeamConferenceId(away);

  const hasSec = homeConf === SEC_CONFERENCE_ID || awayConf === SEC_CONFERENCE_ID;
  const homeMajor = MAJOR_CONFERENCE_IDS.has(homeConf);
  const awayMajor = MAJOR_CONFERENCE_IDS.has(awayConf);

  // 1. Matchup prestige baseline (boosted separation for dual-ranked matchups)
  let basePrestige = 4.0;
  if (hRnk <= 10 && aRnk <= 10) {
    basePrestige = 7.4;
  } else if ((hRnk <= 10 && aRnk <= 25) || (aRnk <= 10 && hRnk <= 25)) {
    basePrestige = 6.8;
  } else if (hRnk <= 25 && aRnk <= 25) {
    basePrestige = 6.3;
  } else if (
    (hRnk <= 25 && awayMajor) ||
    (aRnk <= 25 && homeMajor)
  ) {
    basePrestige = 5.0;
  }

  const prestige = Math.min(10.0, basePrestige + (hasSec ? 0.2 : 0));

  // Pre-tip / starting window (0–15 mins before scheduled start)
  const gameDate = comp?.date || g.date;
  if (gameDate) {
    const diffMinutes = (new Date(gameDate) - new Date()) / 60000;
    if (diffMinutes >= 0 && diffMinutes <= 15) {
      g._isUpcomingStart = true;
      return Number(prestige.toFixed(1));
    }
  }
  g._isUpcomingStart = false;

  const homeScore = parseInt(g.homeScore || 0, 10);
  const awayScore = parseInt(g.awayScore || 0, 10);
  const margin = Math.abs(homeScore - awayScore);
  const isWomens = currentSport === 'wbb';
  const period = getEffectivePeriodForEndState(g.period, g.statusDetail, isWomens);
  const isFirstHalf = isWomens ? period <= 2 : period === 1;

  // Non-Top-10 team leading a Top-10 team by >15 in the 1st half -> 9.0–10.0 surge
  const nonTop10LeadingTop10FirstHalf =
    isFirstHalf &&
    margin > 15 &&
    ((hRnk > 10 && aRnk <= 10 && homeScore > awayScore) ||
     (aRnk > 10 && hRnk <= 10 && awayScore > homeScore));

  if (nonTop10LeadingTop10FirstHalf) {
    const extra = Math.min(1.0, Math.max(0, (margin - 15) * 0.08));
    return Number(Math.min(10.0, 9.0 + extra).toFixed(1));
  }

  // Blowout decay for margins > 15
  if (margin > 15) {
    if (margin > 25) return 0.0;
    const ratio = (margin - 15) / 10; // 0 at 15pt, 1 at 25pt
    return Number(Math.max(0.0, 2.0 * (1 - ratio)).toFixed(1));
  }

  // 2. Blend prestige with margin + time remaining + win probability as game progresses
  const progress = getGameProgress(g, isWomens);
  const wp = extractWinProbability(comp, g);

  // Soften early-game margin penalty: effective blowout threshold scales from 22 pts early down to 15 pts late
  const effectiveBlowoutMargin = 22 - (7 * Math.min(progress, 1.0));
  const rawCloseness = Math.max(0, 1 - margin / effectiveBlowoutMargin);
  const marginCloseness = Math.pow(rawCloseness, 0.75);

  const wpCloseness = wp !== null
    ? Math.max(0, 1 - Math.abs(wp - 0.5) * 2)
    : marginCloseness;

  // Combine win-probability tension and score-margin tension
  const tension = wp !== null
    ? (wpCloseness * 0.6) + (marginCloseness * 0.4)
    : marginCloseness;

  // Late-game urgency ramps up smoothly in the 2nd half / 4th quarter
  const lateFactor = Math.min(1.3, Math.pow(Math.min(progress, 1.15), 1.6));

  // In-game excitement score (0–10)
  const excitement = Math.min(
    10.0,
    2.5 + (tension * 5.0) + (lateFactor * tension * 2.5)
  );

  // Keep prestige dominant early (~92% at tip) before shifting to live tension
  const excitementWeight = Math.min(0.85, 0.08 + Math.pow(progress, 1.25) * 0.77);
  const blended = (prestige * (1 - excitementWeight)) + (excitement * excitementWeight);

  return Number(Math.min(Math.max(blended, 0.0), 10.0).toFixed(1));
}
