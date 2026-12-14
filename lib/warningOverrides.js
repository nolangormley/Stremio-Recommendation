const cache = require('./cache')
const { RULES } = require('./contentWarnings')
const { FILES } = require('./constants')

const FILE = FILES.WARNING_OVERRIDES
// A household label is one of the warning levels, or "none" for no warning.
const LABELS = [...Object.keys(RULES.levels), 'none']

// Shape: { [imdbId]: { level, by, labeledAt } }. One label per title for the whole household.
function read() {
	return cache.read(FILE) || {}
}

// Validates a label from an API request body. Returns { level } or { error }; level null clears.
function parseOverride(body) {
	const { level } = body
	if (level === null) return { level: null }
	if (!LABELS.includes(level)) return { error: `level must be one of ${LABELS.join(', ')}, or null` }
	return { level }
}

function saveOverride(imdbId, level, by) {
	const overrides = read()
	if (level == null) delete overrides[imdbId]
	else overrides[imdbId] = { level, by, labeledAt: new Date().toISOString() }
	cache.write(FILE, overrides)
	return overrides[imdbId] || null
}

// The household's label replaces the DDD and TMDB warnings; "none" removes them.
function applyOverride(imdbId, warnings, overrides = read()) {
	const override = overrides[imdbId]
	if (!override) return warnings
	if (override.level === 'none') return []
	return [{ topic: RULES.topic, level: override.level, source: `household label (${override.by})` }]
}

function overrideLevel(imdbId, overrides = read()) {
	return overrides[imdbId]?.level || null
}

module.exports = { FILE, LABELS, read, parseOverride, saveOverride, applyOverride, overrideLevel }
