const { RULES } = require('./contentWarnings')

// The warning categories that a Stremio install can set (addonConfig.js), with
// the default level of each from the shared rules. A category with level null
// does not decide: the next source does. The pages use the defaults.
const SEVERITY = Object.keys(RULES.levels)

const dddKey = (severity) => `ddd_${(severity || 'unclear').toLowerCase()}`

const CATEGORIES = [
	...RULES.ucm.levels.map(([flag, level]) => ({ key: `ucm_${flag}`, source: 'ucm', level, title: `Unconsenting Media: ${RULES.ucm.flag_names[flag]}` })),
	...RULES.ddd.severity.map(([severity, level]) => ({ key: dddKey(severity), source: 'ddd', level, title: `Does The Dog Die: ${severity.toLowerCase()} votes` })),
	{ key: dddKey(null), source: 'ddd', level: RULES.ddd.unclear_severity, title: 'Does The Dog Die: assault, too few severity votes' },
	{ key: 'tmdb_rape', source: 'tmdb', level: 'rape', title: 'TMDB keyword that names rape' },
	{ key: 'tmdb_other', source: 'tmdb', level: 'sexual_assault', title: 'Other TMDB keyword (sexual assault, abuse, molestation)' }
]

const SOURCES = [
	{ key: 'ucm', title: 'Unconsenting Media' },
	{ key: 'ddd', title: 'Does The Dog Die votes' },
	{ key: 'tmdb', title: 'TMDB keywords' }
]

// { levels: { [category]: level or null }, sources: { [source]: boolean } }
const DEFAULT_SETTINGS = {
	levels: Object.fromEntries(CATEGORIES.map(({ key, level }) => [key, level])),
	sources: Object.fromEntries(SOURCES.map(({ key }) => [key, true]))
}

// The most severe of some levels; null when all are null.
function mostSevere(levels) {
	return SEVERITY.find((level) => levels.includes(level)) || null
}

module.exports = { CATEGORIES, SOURCES, DEFAULT_SETTINGS, SEVERITY, dddKey, mostSevere }
