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
  const totalRegulationPeriods = isWomens ? 4 : 2;
  const periodSeconds = isWomens ? 600 : 1200;
  const period = getEffectivePeriodForEndState(g.period, g.statusDetail, isWomens);
  const isFirstHalf = isWomens ? period <= 2 : period === 1;
  const isFinalRegulationPeriod = period === totalRegulationPeriods;

  const isRankedLeadingBy10InFirstHalf =
    !g.isUpset &&
    isFirstHalf &&
    margin >= 10 &&
    ((hRnk <= 25 && homeScore > awayScore && (aRnk > 25 || hRnk < aRnk)) ||
     (aRnk <= 25 && awayScore > homeScore && (hRnk > 25 || aRnk < hRnk)));

  if (isRankedLeadingBy10InFirstHalf) {
    const ratio = Math.min(1, (margin - 10) / 15);
    return Number(Math.max(0.5, 2.5 * (1 - ratio)).toFixed(1));
  }

  // Second half / late game walk-down when margin stays >= 15 on an active upset
  if (!isFirstHalf && margin >= 15 && g.isUpset) {
    if (/^final\b/i.test(String(g.statusDetail || '').trim()) || period > totalRegulationPeriods) {
      return 0.0;
    }

    const defeatedRank = Number(g.upsetDefeatedRank) || 99;
    const startScore = defeatedRank <= 10 ? 9.0 : defeatedRank <= 25 ? 8.0 : 6.5;
    const rampWindowSeconds = 600;
    const secLeftInPeriod = parseSecondsRemainingInPeriod(g.statusDetail, periodSeconds);

    if (!isFinalRegulationPeriod || secLeftInPeriod >= rampWindowSeconds) {
      return Number(startScore.toFixed(1));
    }

    const remainingFraction = Math.max(0, Math.min(1, secLeftInPeriod / rampWindowSeconds));
    return Number((startScore * remainingFraction).toFixed(1));
  }

  // Blowout decay for margins > 15 (skip if tagged as an upset)
  if (margin > 15 && !g.isUpset) {
    if (margin > 25) return 0.0;
    const ratio = (margin - 15) / 10;
    return Number(Math.max(0.0, 2.0 * (1 - ratio)).toFixed(1));
  }

  // 2. Blend prestige with margin + time remaining + win probability
  const progress = getGameProgress(g, isWomens);
  const wp = extractWinProbability(comp, g);

  const effectiveMargin = Math.max(0, margin - 5);
  const effectiveBlowoutSpan = Math.max(1, (22 - (7 * Math.min(progress, 1.0))) - 5);
  const rawCloseness = Math.max(0, 1 - effectiveMargin / effectiveBlowoutSpan);
  const marginCloseness = Math.pow(rawCloseness, 0.75);

  const wpCloseness = margin <= 5
    ? 1.0
    : wp !== null
      ? Math.max(0, 1 - Math.abs(wp - 0.5) * 2)
      : marginCloseness;

  const tension = wp !== null
    ? (wpCloseness * 0.6) + (marginCloseness * 0.4)
    : marginCloseness;

  const isCrunchTime = margin <= 5 && progress >= 0.75;
  const crunchBoost = isCrunchTime
    ? Math.min(0.65, ((progress - 0.75) / 0.25) * 0.5 + (period > totalRegulationPeriods ? 0.15 : 0))
    : 0;
  const lateFactor = Math.min(1.85, Math.pow(Math.min(progress, 1.15), 1.6) + crunchBoost);

  const excitement = Math.min(
    10.0,
    2.5 + (tension * 5.0) + (lateFactor * tension * 2.5)
  );

  const maxExcitementWeight = isCrunchTime ? 0.95 : 0.85;
  const excitementWeight = Math.min(maxExcitementWeight, 0.08 + Math.pow(progress, 1.25) * (maxExcitementWeight - 0.08));
  let blended = (prestige * (1 - excitementWeight)) + (excitement * excitementWeight);

  // 3. Mirror the upset tag directly as a priority boost
  if (g.isUpset) {
    const defeatedRank = Number(g.upsetDefeatedRank) || 99;
    const upsetBoost = defeatedRank <= 5 ? 1.5 : defeatedRank <= 15 ? 1.1 : 0.8;
    blended += upsetBoost;
  }

  return Number(Math.min(Math.max(blended, 0.0), 10.0).toFixed(1));
}
