const ddd = require('./ddd')
const ucm = require('./ucm')
const { applyOverride, overrideLevel } = require('./warningOverrides')

// The warnings a title shows, from the strongest source down: the household
// label, else an Unconsenting Media entry that decides, else DDD votes that
// decide, else the TMDB keywords in `warnings`.
// `options` are the Stremio settings (addonConfig.js); the pages use the defaults.
function resolveWarnings(imdbId, warnings = [], options = {}) {
	return applyOverride(imdbId, ucm.applyUcm(ddd.applyDdd(warnings, ddd.readRecord(imdbId)), ucm.readRecord(imdbId), options))
}

// Applies the cached sources to cards that carry engine warnings, so a label,
// a sync, a lazy fetch or a backfill shows at once, without an engine rebuild.
// `label` is the household label, or null.
function withWarningSources(cards) {
	return cards.map((card) => ({ ...card, warnings: resolveWarnings(card.id, card.warnings), label: overrideLevel(card.id) }))
}

module.exports = { resolveWarnings, withWarningSources }
