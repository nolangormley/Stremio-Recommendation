const fs = require('fs')
const path = require('path')

// The engine (engine/src/engine/content_warnings.py) reads the same rules,
// so the /check page and the Stremio rows flag the same keywords.
const RULES = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'engine', 'src', 'engine', 'content_warning_rules.json'), 'utf8'))
const KEYWORDS = new Set(RULES.keywords)
const escape = (word) => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const WHOLE_WORDS = new RegExp(`\\b(${RULES.whole_words.map(escape).join('|')})\\b`)

// The keywords that flag the topic, de-duplicated and sorted.
function matchingKeywords(keywords) {
	return [...new Set(keywords.filter((keyword) => KEYWORDS.has(keyword) || WHOLE_WORDS.test(keyword)))].sort()
}

// The same shape as the engine's warnings: [{ topic, source }], empty when no keyword matches.
function keywordWarnings(keywords) {
	const matches = matchingKeywords(keywords)
	return matches.length ? [{ topic: RULES.topic, source: `TMDB keyword: ${matches.join(', ')}` }] : []
}

module.exports = { matchingKeywords, keywordWarnings, TOPIC: RULES.topic }
