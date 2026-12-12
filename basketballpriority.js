const MAJOR_CONFERENCE_IDS = new Set(['1', '4', '7', '8']); // ACC, Big 12, Big Ten, SEC
const SEC_CONFERENCE_ID = '8';

function getTeamConferenceId(competitor) {
  return String(
    competitor?.conferenceId ||
    competitor?.team?.conferenceId ||
    competitor?.team?.conference?.id ||
    ''
  );
}

function getRankedNumber(competitor) {
  const r = competitor?.curatedRank?.current;
  return r && r > 0 && r <= 25 ? r : 99;
}

function extractWinProbability(comp, g) {
  const rawProb =
    comp?.situation?.lastPlay?.probability?.homeWinPercentage ??
    g?.rawEvent?.situation?.lastPlay?.probability?.homeWinPercentage ??
    null;

  if (rawProb === null || rawProb === undefined || Number.isNaN(Number(rawProb))) {
    return null;
  }
  const num = Number(rawProb);
  return num > 1 ? num / 100 : Math.min(Math.max(num, 0), 1);
}

function parseSecondsRemainingInPeriod(statusDetail, periodSeconds) {
  const detail = String(statusDetail || '').trim();
  if (!detail) return periodSeconds;

  // End of half/quarter/period or halftime means 0 seconds left in that segment
  if (/\b(end\s+of|halftime|end\s+q\d|end\s+h\d|eot)\b/i.test(detail)) {
    return 0;
  }

  // Standard MM:SS or M:SS (including optional tenths like 0:04.2)
  const colonMatch = detail.match(/\b(\d+):(\d+(?:\.\d+)?)\b/);
  if (colonMatch) {
    const mins = parseInt(colonMatch[1], 10);
    const secs = parseFloat(colonMatch[2]);
    return Math.min(periodSeconds, Math.max(0, mins * 60 + secs));
  }

  // Sub-minute clock like "12.4" or "8s"
  const secOnlyMatch = detail.match(/\b(\d+(?:\.\d+)?)\s*(?:s|sec)?\b/i);
  if (secOnlyMatch && !/\b(q\d|h\d|ot|period|half)\b/i.test(detail)) {
    return Math.min(periodSeconds, Math.max(0, parseFloat(secOnlyMatch[1])));
  }

  return periodSeconds;
}

function getEffectivePeriodForEndState(rawPeriod, statusDetail, isWomens) {
  const detail = String(statusDetail || '').trim();
  const period = Math.max(1, parseInt(rawPeriod || 1, 10));

  // Guard when ESPN advances period before updating statusDetail from a prior period end
  if (/\bend\s+of\s+(1st|first|q1|1q)\b/i.test(detail) && period > 1) {
    return 1;
  }
  if ((/\bend\s+of\s+(2nd|second|q2|2q)\b/i.test(detail) || /\bhalftime\b/i.test(detail)) && period > 2) {
    return 2;
  }
  if (isWomens && /\bend\s+of\s+(3rd|third|q3|3q)\b/i.test(detail) && period > 3) {
    return 3;
  }

  return period;
}

function getGameProgress(g, isWomens) {
  const detail = String(g.statusDetail || '').trim();
  const period = getEffectivePeriodForEndState(g.period, detail, isWomens);
  const totalRegulationPeriods = isWomens ? 4 : 2;
  const periodSeconds = isWomens ? 600 : 1200;
  const totalRegulationSeconds = totalRegulationPeriods * periodSeconds;

  if (/^final\b/i.test(detail)) {
    return 1;
  }

  const clockRemInPeriod = parseSecondsRemainingInPeriod(detail, periodSeconds);

  if (period > totalRegulationPeriods) {
    const otIndex = period - totalRegulationPeriods;
    const otSeconds = 300; // 5-minute college overtime
    const otElapsed = Math.min(otSeconds, Math.max(0, otSeconds - clockRemInPeriod));
    return 1 + ((otIndex - 1) * otSeconds + otElapsed) / totalRegulationSeconds;
  }

  const completedPeriods = Math.max(0, period - 1);
  const elapsedSeconds =
    completedPeriods * periodSeconds +
    Math.max(0, periodSeconds - clockRemInPeriod);

  return Math.min(Math.max(elapsedSeconds / totalRegulationSeconds, 0), 1);
}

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

  const isNonTop10LeadingTop10 =
    margin >= 15 &&
    ((hRnk > 10 && aRnk <= 10 && homeScore > awayScore) ||
     (aRnk > 10 && hRnk <= 10 && awayScore > homeScore));

  const isUnderdogLeadingRanked =
    margin >= 15 &&
    ((hRnk <= 25 && aRnk > hRnk && awayScore > homeScore) ||
     (aRnk <= 25 && hRnk > aRnk && homeScore > awayScore));

  const isRankedOutsideTop10Trailing =
    margin >= 15 &&
    ((hRnk > 10 && hRnk <= 25 && homeScore < awayScore) ||
     (aRnk > 10 && aRnk <= 25 && awayScore < homeScore));

  // First half: keep surge / minimum-8 rules
  if (isFirstHalf && margin >= 15) {
    if (isNonTop10LeadingTop10) {
      const extra = Math.min(1.0, Math.max(0, (margin - 15) * 0.08));
      return Number(Math.min(10.0, 9.0 + extra).toFixed(1));
    }

    if (isUnderdogLeadingRanked) {
      return Number(Math.max(6.5, prestige).toFixed(1));
    }

    if (isRankedOutsideTop10Trailing) {
      const extra = Math.min(1.0, Math.max(0, (margin - 15) * 0.05));
      return Number(Math.max(8.0, Math.min(9.0, 8.0 + extra)).toFixed(1));
    }
  }

  // Second half / late game walk-down when margin stays >= 15:
  // Holds steady until 10:00 (600s) left in final regulation period, then walks down to 0.0
  if (!isFirstHalf && margin >= 15 && (isNonTop10LeadingTop10 || isUnderdogLeadingRanked || isRankedOutsideTop10Trailing)) {
    if (/^final\b/i.test(String(g.statusDetail || '').trim()) || period > totalRegulationPeriods) {
      return 0.0;
    }

    const startScore = isNonTop10LeadingTop10
      ? 9.0
      : isUnderdogLeadingRanked
        ? 6.5
        : 8.0;
    const rampWindowSeconds = 600; // last 10 minutes
    const secLeftInPeriod = parseSecondsRemainingInPeriod(g.statusDetail, periodSeconds);

    if (!isFinalRegulationPeriod || secLeftInPeriod >= rampWindowSeconds) {
      return Number(startScore.toFixed(1));
    }

    const remainingFraction = Math.max(0, Math.min(1, secLeftInPeriod / rampWindowSeconds));
    return Number((startScore * remainingFraction).toFixed(1));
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

  // Treat any margin <= 5 points as identical (max closeness = 1.0); start decaying above 5 points
  const effectiveMargin = Math.max(0, margin - 5);
  const effectiveBlowoutSpan = Math.max(1, (22 - (7 * Math.min(progress, 1.0))) - 5);
  const rawCloseness = Math.max(0, 1 - effectiveMargin / effectiveBlowoutSpan);
  const marginCloseness = Math.pow(rawCloseness, 0.75);

  // Within a 5-point game, keep win-probability tension at full weight so clock drives the score
  const wpCloseness = margin <= 5
    ? 1.0
    : wp !== null
      ? Math.max(0, 1 - Math.abs(wp - 0.5) * 2)
      : marginCloseness;

  // Combine win-probability tension and score-margin tension
  const tension = wp !== null
    ? (wpCloseness * 0.6) + (marginCloseness * 0.4)
    : marginCloseness;

  // Late-game urgency ramps up smoothly, with extra crunch-time boost when margin <= 5 in final stretch
  const isCrunchTime = margin <= 5 && progress >= 0.75;
  const crunchBoost = isCrunchTime
    ? Math.min(0.65, ((progress - 0.75) / 0.25) * 0.5 + (period > totalRegulationPeriods ? 0.15 : 0))
    : 0;
  const lateFactor = Math.min(1.85, Math.pow(Math.min(progress, 1.15), 1.6) + crunchBoost);

  // In-game excitement score (0–10)
  const excitement = Math.min(
    10.0,
    2.5 + (tension * 5.0) + (lateFactor * tension * 2.5)
  );

  // Let crunch-time close games outweigh early prestige (up to 95% live weight)
  const maxExcitementWeight = isCrunchTime ? 0.95 : 0.85;
  const excitementWeight = Math.min(maxExcitementWeight, 0.08 + Math.pow(progress, 1.25) * (maxExcitementWeight - 0.08));
  const blended = (prestige * (1 - excitementWeight)) + (excitement * excitementWeight);

  return Number(Math.min(Math.max(blended, 0.0), 10.0).toFixed(1));
}
