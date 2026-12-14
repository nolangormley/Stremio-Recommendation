const ddd = require('./ddd')
const ucm = require('./ucm')
const { keywordWarning } = require('./contentWarnings')
const { DEFAULT_SETTINGS } = require('./warningSettings')
const { applyOverride, overrideLevel, read: readOverrides } = require('./warningOverrides')

// The automatic warnings, from the strongest source down: an Unconsenting
// Media entry that decides, else DDD votes that decide, else the TMDB keyword
// matches. A source that is off in the settings is skipped, also its clears.
function automaticWarnings(imdbId, keywords, { levels, sources }) {
	if (sources.ucm) {
		const result = ucm.verdict(ucm.readRecord(imdbId), levels)
		if (result) return result.level ? [ucm.toWarning(result)] : []
	}
	const keyword = sources.tmdb ? keywordWarning(keywords, levels) : null
	if (sources.ddd) {
		const result = ddd.verdict(ddd.readRecord(imdbId), levels)
		if (result) return result.level ? [ddd.toWarning(result, keyword)] : []
	}
	return keyword ? [keyword] : []
}

// The warnings a title shows: the household label if there is one, else the
// automatic warnings. `keywords` are the title's matching TMDB keywords (the
// engine sends them with each card); `settings` are a Stremio install's
// choices (addonConfig.js), and the pages use the defaults.
function resolveWarnings(imdbId, keywords = [], settings = DEFAULT_SETTINGS, overrides = undefined) {
	return applyOverride(imdbId, automaticWarnings(imdbId, keywords, settings), overrides)
}

// Adds the warnings to cards that carry `keywords`, so a label, a sync, a lazy
// fetch or a backfill shows at once, without an engine rebuild. `label` is the
// household label, or null.
function withWarningSources(cards) {
	const overrides = readOverrides()
	return cards.map((card) => ({
		...card,
		warnings: resolveWarnings(card.id, card.keywords, DEFAULT_SETTINGS, overrides),
		label: overrideLevel(card.id, overrides)
	}))
}

module.exports = { resolveWarnings, withWarningSources }
