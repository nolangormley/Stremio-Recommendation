const cache = require('./cache')
const { FILES } = require('./constants')

const FILE = FILES.RATINGS
const PROFILE_NAME = /^[\w -]{1,24}$/
const RESERVED_PROFILES = new Set(['household', '__proto__', 'constructor', 'prototype'])

// Shape: { profiles: { [profile]: { [imdbId]: Judgement } } }
// Judgement is { rating: 1-10 }, one flag, or { verdict }, each with ratedAt,
// an optional holdout/testSet marker, source and passAt.
// Verdicts come from the Feedback tab (loved, fine, disliked, want, maybe) and the
// live page (want for a thumbs-up, pass for a thumbs-down: "not tonight").
// Flags are unseen, notInterested, and dismissed. "unseen" and "dismissed"
// (played briefly, no opinion) say nothing about taste; "notInterested" is
// an explicit negative. A "pass" on a title marked "want" keeps the want and
// adds passAt, so "not tonight" does not erase want intent.
function read() {
	return cache.read(FILE) || { profiles: {} }
}

function listProfiles() {
	return Object.keys(read().profiles)
}

function isValidProfileName(name) {
	if (typeof name !== 'string') return false
	const trimmed = name.trim()
	return PROFILE_NAME.test(trimmed) && !RESERVED_PROFILES.has(trimmed.toLowerCase())
}

function createProfile(name) {
	const data = read()
	const trimmed = name.trim()
	if (!Object.hasOwn(data.profiles, trimmed)) data.profiles[trimmed] = {}
	cache.write(FILE, data)
	return Object.keys(data.profiles)
}

function forProfile(profile) {
	const data = read()
	return Object.hasOwn(data.profiles, profile) ? data.profiles[profile] : {}
}

// The mean of the first rating and any re-rates, or null when not rated.
// The engine uses the same mean for seed weights (`rating_of()`).
function effectiveRating(judgement) {
	if (judgement?.rating == null) return null
	const values = [judgement.rating, ...(judgement.rerates || []).map((entry) => entry.rating)]
	return values.reduce((sum, rating) => sum + rating, 0) / values.length
}

const FLAGS = ['unseen', 'notInterested', 'dismissed']
const VERDICTS = ['loved', 'fine', 'disliked', 'want', 'maybe', 'pass']
// Where a Feedback-tab pick came from (engine or random exploration), or a /live save.
const SOURCES = ['engine', 'explore', 'live']

// Validates a judgement from an API request body. Returns { judgement } or { error }.
// A judgement is a rating, one flag, or one verdict. `holdout: true` marks a
// test-set judgement, which the engine never uses as a seed; `testSet: true`
// records that an answer belongs to the fixed test set even if the file moves.
// `source` records where a pick came from.
function parseJudgement(body) {
	const { rating, verdict, source } = body
	if (verdict != null && !VERDICTS.includes(verdict)) return { error: `verdict must be one of ${VERDICTS.join(', ')}` }
	if (source != null && !SOURCES.includes(source)) return { error: `source must be one of ${SOURCES.join(', ')}` }

	const hasRating = Object.hasOwn(body, 'rating')
	const kinds = [
		...FLAGS.filter((flag) => body[flag] === true),
		...(verdict != null ? ['verdict'] : []),
		...(hasRating ? ['rating'] : [])
	]
	if (kinds.length > 1) return { error: `${kinds.join(' and ')} are exclusive` }

	const holdout = {
		...(body.holdout === true ? { holdout: true } : {}),
		...(body.testSet === true ? { testSet: true } : {}),
		...(source != null ? { source } : {})
	}
	if (hasRating) {
		if (rating === null) return { judgement: null }
		if (!Number.isInteger(rating) || rating < 1 || rating > 10) {
			return { error: 'rating must be an integer 1-10, or null' }
		}
		return { judgement: { rating, ...holdout } }
	}
	if (verdict != null) return { judgement: { verdict, ...holdout } }
	if (kinds.length === 1) return { judgement: { [kinds[0]]: true, ...holdout } }
	return { error: 'rating, verdict or flag required' }
}

// What the last judge() call replaced, per profile and title (null for no
// judgement), so that an undo can put it back. It is kept in memory only:
// after a restart, an undo clears the title.
const replaced = new Map()
const replacedKey = (profile, imdbId) => `${profile}\n${imdbId}`

// `judgement` is from parseJudgement(), or null to clear.
function judge(profile, imdbId, judgement) {
	const data = read()
	if (!Object.hasOwn(data.profiles, profile)) throw new Error(`unknown profile: ${profile}`)
	const judgements = data.profiles[profile]
	const previous = judgements[imdbId] ?? null
	const now = new Date().toISOString()

	replaced.set(replacedKey(profile, imdbId), previous)
	if (judgement == null) delete judgements[imdbId]
	else if (judgement.verdict === 'pass' && previous?.verdict === 'want') {
		// "Not tonight" keeps the want and records when it was passed.
		judgements[imdbId] = { ...previous, passAt: now }
	} else judgements[imdbId] = { ...judgement, ratedAt: now }

	cache.write(FILE, data)
	return judgements[imdbId] || null
}

// Takes back the last judge() call for a title: the judgement it replaced
// comes back as it was (for example the "want" of a title that was then
// rated by mistake), or the title becomes unjudged again.
function undoJudgement(profile, imdbId) {
	const data = read()
	if (!Object.hasOwn(data.profiles, profile)) throw new Error(`unknown profile: ${profile}`)
	const judgements = data.profiles[profile]

	const key = replacedKey(profile, imdbId)
	const previous = replaced.get(key) ?? null
	replaced.delete(key)
	if (previous == null) delete judgements[imdbId]
	else judgements[imdbId] = previous

	cache.write(FILE, data)
	return previous
}

// A second rating of a title rated before, from a re-rate card in the deck.
// The first rating stays; each new one is added to `rerates`, and the engine
// uses the mean. `rating` null removes the last re-rate (undo).
function rerate(profile, imdbId, rating) {
	const data = read()
	const judgements = Object.hasOwn(data.profiles, profile) ? data.profiles[profile] : {}
	const judgement = Object.hasOwn(judgements, imdbId) ? judgements[imdbId] : null
	if (judgement?.rating == null) return { error: 'only a rated title can be rated again' }
	if (rating != null && (!Number.isInteger(rating) || rating < 1 || rating > 10)) {
		return { error: 'rating must be an integer 1-10, or null' }
	}
	const rerates = rating == null
		? (judgement.rerates || []).slice(0, -1)
		: [...(judgement.rerates || []), { rating, ratedAt: new Date().toISOString() }]
	if (rerates.length) judgement.rerates = rerates
	else delete judgement.rerates
	cache.write(FILE, data)
	return { judgement }
}

const OUTCOMES = ['first', 'second', 'tie']

// "Which did you like more?" for two titles with the same rating. The winner
// gets the loser in `beats`; a tie is kept in `ties` of the first title. The
// engine fits these within each rating level. `outcome` null removes the answer (undo).
function compare(profile, first, second, outcome) {
	const data = read()
	const judgements = Object.hasOwn(data.profiles, profile) ? data.profiles[profile] : {}
	if (judgements[first]?.rating == null || judgements[second]?.rating == null) return { error: 'both titles must be rated' }
	if (first === second) return { error: 'two different titles are needed' }
	if (outcome === undefined) return { error: `outcome is required: ${OUTCOMES.join(', ')}, or null` }
	if (outcome != null && !OUTCOMES.includes(outcome)) return { error: `outcome must be one of ${OUTCOMES.join(', ')}, or null` }

	for (const [id, other] of [[first, second], [second, first]]) {
		for (const key of ['beats', 'ties']) {
			const rest = (judgements[id][key] || []).filter((entry) => entry !== other)
			if (rest.length) judgements[id][key] = rest
			else delete judgements[id][key]
		}
	}
	if (outcome === 'tie') judgements[first].ties = [...(judgements[first].ties || []), second]
	else if (outcome) {
		const [winner, loser] = outcome === 'first' ? [first, second] : [second, first]
		judgements[winner].beats = [...(judgements[winner].beats || []), loser]
	}
	cache.write(FILE, data)
	return { judgements: { [first]: judgements[first], [second]: judgements[second] } }
}

module.exports = {
	listProfiles,
	isValidProfileName,
	createProfile,
	forProfile,
	effectiveRating,
	parseJudgement,
	judge,
	undoJudgement,
	rerate,
	compare
}
