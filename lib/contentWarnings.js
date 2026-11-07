const fs = require('fs')
const path = require('path')

// The engine (engine/src/engine/content_warnings.py) reads the same rules,
// so the /check page and the Stremio rows flag the same titles.
const RULES = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'engine', 'src', 'engine', 'content_warning_rules.json'), 'utf8'))
const KEYWORDS = new Set(RULES.keywords)
const NOT_RAPE = new Set(RULES.not_rape_keywords)
const escape = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const WHOLE_WORDS = new RegExp(`\\b(${RULES.whole_words.map(escape).join('|')})\\b`)

// The keywords that flag the topic, de-duplicated and sorted.
function matchingKeywords(keywords) {
	return [...new Set(keywords.filter((keyword) => KEYWORDS.has(keyword) || WHOLE_WORDS.test(keyword)))].sort()
}

// `rape` when a keyword names rape ("gang rape"; not "attempted rape"), else `sexual_assault`.
function keywordLevel(matches) {
	return matches.some((keyword) => WHOLE_WORDS.test(keyword) && !NOT_RAPE.has(keyword)) ? 'rape' : 'sexual_assault'
}

// The warning { topic, level, source } of some matching keywords (`matchingKeywords()`),
// at the level that `levels` (warningSettings.js) sets for `tmdb_rape` or `tmdb_other`.
// Null without a match, or when that category has no level.
function keywordWarning(matches, levels) {
	if (!matches?.length) return null
	const level = levels[keywordLevel(matches) === 'rape' ? 'tmdb_rape' : 'tmdb_other']
	return level ? { topic: RULES.topic, level, source: `TMDB keyword: ${matches.join(', ')}` } : null
}

// The Stremio description line: "Warning: rape or explicit sexual assault (11 of 12 DDD voters)."
function warningLine(warning) {
	return `Warning: ${(RULES.levels[warning.level] || warning.topic).toLowerCase()} (${warning.source}).`
}

module.exports = { matchingKeywords, keywordWarning, warningLine, RULES, TOPIC: RULES.topic }
