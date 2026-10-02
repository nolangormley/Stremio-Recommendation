const cache = require('./cache')

const FILE = 'ratings.json'
const PROFILE_NAME = /^[\w -]{1,24}$/

// Shape: { profiles: { [profile]: { [imdbId]: Judgement } } }
// Judgement is { rating: 1-10, ratedAt }, or one flag with ratedAt:
// { unseen: true }, { notInterested: true }, or { dismissed: true }.
// "unseen" and "dismissed" (played briefly, no opinion) say nothing about
// taste; "notInterested" is an explicit negative.
function read() {
	return cache.read(FILE) || { profiles: {} }
}

function listProfiles() {
	return Object.keys(read().profiles)
}

function isValidProfileName(name) {
	return typeof name === 'string' && PROFILE_NAME.test(name.trim())
}

function createProfile(name) {
	const data = read()
	const trimmed = name.trim()
	if (!data.profiles[trimmed]) data.profiles[trimmed] = {}
	cache.write(FILE, data)
	return Object.keys(data.profiles)
}

function forProfile(profile) {
	return read().profiles[profile] || {}
}

// Validates a judgement from an API request body. Returns { judgement } or { error }.
const FLAGS = ['unseen', 'notInterested', 'dismissed']

function parseJudgement(body) {
	const flags = FLAGS.filter((flag) => body[flag] === true)
	if (flags.length > 1) return { error: `${flags.join(' and ')} are exclusive` }
	if (flags.length === 1) return { judgement: { [flags[0]]: true } }
	const { rating } = body
	if (rating == null) return { judgement: null }
	if (!Number.isInteger(rating) || rating < 1 || rating > 10) {
		return { error: 'rating must be an integer 1-10, or null' }
	}
	return { judgement: { rating } }
}

// `judgement` is { rating }, a single flag, or null to clear.
function judge(profile, imdbId, judgement) {
	const data = read()
	const judgements = data.profiles[profile]
	if (!judgements) throw new Error(`unknown profile: ${profile}`)

	if (judgement == null) delete judgements[imdbId]
	else judgements[imdbId] = { ...judgement, ratedAt: new Date().toISOString() }

	cache.write(FILE, data)
	return judgements[imdbId] || null
}

// Mean rating per title across all profiles that rated it, in the
// { [imdbId]: { rating } } shape that the recommender reads.
function householdRatings() {
	const sums = new Map()
	for (const judgements of Object.values(read().profiles)) {
		for (const [imdbId, judgement] of Object.entries(judgements)) {
			if (judgement.rating == null) continue
			const sum = sums.get(imdbId) || { total: 0, count: 0 }
			sum.total += judgement.rating
			sum.count += 1
			sums.set(imdbId, sum)
		}
	}
	return Object.fromEntries(Array.from(sums, ([imdbId, sum]) => [imdbId, { rating: sum.total / sum.count }]))
}

// How much a watched title's rating should weigh in generating
// recommendations. 1-3 excludes it entirely (don't recommend more of what
// you disliked); unrated is treated as neutral, same as a middling rating.
function weightForRating(rating) {
	if (rating == null) return 1
	if (rating <= 3) return 0
	if (rating <= 5) return 0.5
	if (rating <= 7) return 1
	if (rating <= 9) return 1.75
	return 2.5
}

module.exports = {
	listProfiles,
	isValidProfileName,
	createProfile,
	forProfile,
	parseJudgement,
	judge,
	householdRatings,
	weightForRating
}
