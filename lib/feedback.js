const cache = require('./cache')
const { PICKS_FILE } = require('./engine')
const { withDetails } = require('./details')
const { FILES } = require('./constants')

const TEST_SETS_FILE = FILES.TEST_SETS
const TEST_SET_SIZE = 60
// Every fourth card in the picks queue is a random title, so that feedback
// does not only confirm what the engine already believes.
const EXPLORE_EVERY = 4

// A title is still open for feedback when the profile has not judged it, or
// has only said "haven't seen" (a verdict can still follow).
function isOpen(judgement) {
	return !judgement || (judgement.unseen && !judgement.holdout)
}

function toCard(item, type) {
	return {
		id: item.id,
		type,
		name: item.name,
		year: item.year ?? null,
		vibes: item.vibes || [],
		warnings: item.warnings || [],
		keywords: item.keywords || [],
		poster: `https://images.metahub.space/poster/medium/${item.id}/img`
	}
}

// Stored test-set cards were saved without keyword matches. The picks file's
// keyword map fills them in on the next read.
function withPicksKeywords(cards, picks) {
	const saved = picks?.keywords || {}
	return cards.map((card) => ({
		...card,
		keywords: card.keywords?.length ? card.keywords : (saved[card.id] || [])
	}))
}

// The test set is fixed the first time it is asked for: the first
// TEST_SET_SIZE titles of the profile's exploration sample.
function testSet(profile, picks) {
	const sets = cache.read(TEST_SETS_FILE) || {}
	if (!sets[profile]) {
		const explore = picks?.profiles?.[profile]?.explore || []
		if (explore.length < TEST_SET_SIZE) return null
		sets[profile] = explore.slice(0, TEST_SET_SIZE).map((item) => toCard(item, item.kind))
		cache.write(TEST_SETS_FILE, sets)
	}
	return sets[profile]
}

function testQueue(profile, judgements, picks) {
	const set = testSet(profile, picks)
	if (!set) return { cards: [], progress: null }
	const done = set.filter((card) => judgements[card.id]?.holdout).length
	return {
		cards: set.filter((card) => !judgements[card.id]?.holdout).map((card) => ({ ...card, testSet: true })),
		progress: { done, total: set.length }
	}
}

function interleave(first, second) {
	const result = []
	for (let ii = 0; ii < Math.max(first.length, second.length); ii++) {
		if (ii < first.length) result.push(first[ii])
		if (ii < second.length) result.push(second[ii])
	}
	return result
}

// Engine picks (movies and series alternating), with an exploration title in
// every EXPLORE_EVERY-th place. The two kinds of card look the same.
function picksQueue(profile, judgements, picks, count) {
	const lists = picks?.profiles?.[profile]
	if (!lists) return { cards: [], progress: null }
	// The first TEST_SET_SIZE exploration titles are reserved for the test set,
	// even before it exists, so a test title is never answered as a pick first.
	const stored = (cache.read(TEST_SETS_FILE) || {})[profile]
	const testIds = new Set((stored || (lists.explore || []).slice(0, TEST_SET_SIZE)).map((card) => card.id))
	const open = (card) => isOpen(judgements[card.id]) && !testIds.has(card.id)

	// `source` travels with the answer, so the "yes" rate of engine picks can be
	// compared with that of random exploration cards.
	const engine = interleave(
		lists.movie.map((item) => ({ ...toCard(item, 'movie'), source: 'engine' })),
		lists.series.map((item) => ({ ...toCard(item, 'series'), source: 'engine' }))
	).filter(open)
	const explore = (lists.explore || []).map((item) => ({ ...toCard(item, item.kind), source: 'explore' })).filter(open)

	const cards = []
	const seen = new Set()
	while (cards.length < count && (engine.length || explore.length)) {
		const fromExplore = (cards.length + 1) % EXPLORE_EVERY === 0 && explore.length
		const card = (fromExplore ? explore : engine.length ? engine : explore).shift()
		if (!seen.has(card.id)) {
			seen.add(card.id)
			cards.push(card)
		}
	}
	return { cards, progress: null }
}

async function feedbackQueue({ profile, judgements, mode, count, tmdbClient }) {
	const picks = cache.read(PICKS_FILE)
	const queue = mode === 'test' ? testQueue(profile, judgements, picks) : picksQueue(profile, judgements, picks, count)
	const cards = withPicksKeywords(queue.cards.slice(0, count), picks)
	return { ...queue, cards: await withDetails(cards, tmdbClient) }
}

module.exports = { feedbackQueue, TEST_SET_SIZE, EXPLORE_EVERY }
