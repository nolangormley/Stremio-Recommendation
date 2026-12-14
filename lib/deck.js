const cache = require('./cache')
const ratings = require('./ratings')

const POOL_FILE = 'deck-pool.json'
const TMDB_TYPE = { movie: 'movie', series: 'tv' }
// 50 pages x 20 results = the 1000 most-voted titles per type.
const MAX_PAGES = 50
// A re-rate card asks again about a mid rating (within MID_BAND standard
// deviations of the profile mean) given at least RERATE_MIN_DAYS ago. Mid
// ratings are the least repeatable, so the answers estimate the rating noise.
const MID_BAND = 1
const RERATE_MIN_DAYS = 14
// The position of the re-rate card in a batch; smaller batches get none.
const RERATE_POSITION = 10
// The position of the "which did you like more?" card in a batch.
const PAIR_POSITION = 5
// One more than the bar shows, so that the title on screen can be left out.
const ANCHORS_PER_SCORE = 3

function emptyPool() {
	return {
		movie: { pagesFetched: 0, items: [], exhausted: false },
		series: { pagesFetched: 0, items: [], exhausted: false }
	}
}

function toCard(type, imdbId, candidate) {
	return {
		id: imdbId,
		type,
		name: candidate.title || candidate.name,
		year: (candidate.release_date || candidate.first_air_date || '').slice(0, 4) || null,
		poster: candidate.poster_path ? `https://image.tmdb.org/t/p/w500${candidate.poster_path}` : null,
		overview: candidate.overview || ''
	}
}

// Most-voted first: the titles a person is most likely to have seen.
async function fetchPage(tmdbClient, type, page) {
	const tmdbType = TMDB_TYPE[type]
	const result = await tmdbClient.discover(tmdbType, { sort_by: 'vote_count.desc', page })
	const results = result.results || []
	const settled = await Promise.allSettled(
		results.map(async (candidate) => {
			const ext = await tmdbClient.externalIds(tmdbType, candidate.id)
			return ext.imdb_id ? toCard(type, ext.imdb_id, candidate) : null
		})
	)
	return {
		cards: settled.filter((outcome) => outcome.status === 'fulfilled' && outcome.value).map((outcome) => outcome.value),
		totalPages: Number.isInteger(result.total_pages) ? result.total_pages : null,
		failed: settled.filter((outcome) => outcome.status === 'rejected').length
	}
}

// A verdict from the Feedback tab other than want/maybe/pass also means the title was seen.
const SEEN_VERDICTS = new Set(['loved', 'fine', 'disliked'])

function unjudged(items, judged) {
	return items.filter((card) => !judged.has(card.id))
}

// Titles that another profile has rated. The household watches together, so
// these are the pool titles this profile most likely has seen too.
function seenByOthers(profile) {
	const seen = new Map()
	for (const other of ratings.listProfiles()) {
		if (other === profile) continue
		for (const [id, judgement] of Object.entries(ratings.forProfile(other))) {
			if (judgement.rating != null || SEEN_VERDICTS.has(judgement.verdict)) seen.set(id, other)
		}
	}
	return seen
}

// Titles seen by another profile come first; each group keeps the vote-count order.
function householdFirst(cards, seenBy) {
	const seenCards = cards.filter((card) => seenBy.has(card.id)).map((card) => ({ ...card, seenBy: seenBy.get(card.id) }))
	return [...seenCards, ...cards.filter((card) => !seenBy.has(card.id))]
}

// Alternates between types so a mixed deck does not show 1000 movies first.
function pickCards(pool, judged, types, count, seenBy = new Map()) {
	const queues = types.map((type) => householdFirst(unjudged(pool[type].items, judged), seenBy))
	const cards = []
	for (let ii = 0; cards.length < count && queues.some((queue) => ii < queue.length); ii++) {
		for (const queue of queues) {
			if (ii < queue.length && cards.length < count) cards.push(queue[ii])
		}
	}
	return cards
}

async function topUp(tmdbClient, pool, type, judged, count) {
	const bucket = pool[type]
	let changed = false
	while (!bucket.exhausted && unjudged(bucket.items, judged).length < count && bucket.pagesFetched < MAX_PAGES) {
		const page = bucket.pagesFetched + 1
		const known = new Set(bucket.items.map((card) => card.id))
		const { cards, totalPages, failed } = await fetchPage(tmdbClient, type, page)
		const fresh = cards.filter((card) => !known.has(card.id))
		if (fresh.length) {
			bucket.items.push(...fresh)
			changed = true
		}
		if (failed) {
			// Leave the page number where it is, so the next call retries it.
			changed = true
			break
		}
		bucket.pagesFetched = page
		changed = true
		if (!cards.length || (totalPages !== null && page >= totalPages)) bucket.exhausted = true
	}
	return changed
}

// A title from the Stremio history, as a deck card. The person (or the
// household) has started it, so it is much more likely to get a rating than
// a title from the TMDB pool.
function watchedCard(item) {
	return {
		id: item.id,
		type: item.type,
		name: item.name,
		year: null,
		poster: `https://images.metahub.space/poster/medium/${item.id}/img`,
		overview: '',
		watched: true,
		lastWatched: item.lastWatched
	}
}

// The oldest mid rating of a pool title that was never rated again, as a
// re-rate card, or null. The card does not carry the earlier rating, so it
// cannot anchor the new one.
function rerateCard(pool, types, judgements, now = Date.now()) {
	const values = Object.values(judgements).map(ratings.effectiveRating).filter((rating) => rating != null)
	if (values.length < 2) return null
	const mean = values.reduce((sum, rating) => sum + rating, 0) / values.length
	const spread = Math.sqrt(values.reduce((sum, rating) => sum + (rating - mean) ** 2, 0) / values.length) || 1
	const cutoff = now - RERATE_MIN_DAYS * 24 * 60 * 60 * 1000
	const candidates = types.flatMap((type) => pool[type].items).filter((card) => {
		const judgement = judgements[card.id]
		const rating = ratings.effectiveRating(judgement)
		return rating != null && !judgement.rerates && !judgement.holdout
			&& Date.parse(judgement.ratedAt) < cutoff
			&& Math.abs(rating - mean) / spread < MID_BAND
	})
	if (!candidates.length) return null
	const oldest = candidates.reduce((best, card) => Date.parse(judgements[card.id].ratedAt) < Date.parse(judgements[best.id].ratedAt) ? card : best)
	return { ...oldest, rerate: true }
}

// Two pool titles of one type with the same rating that were never compared,
// as a "which did you like more?" card, or null. The rating level with the
// fewest answers per title goes first; within it, the titles with the fewest
// answers, then the most-voted.
function pairCard(pool, types, judgements) {
	const answered = new Set()
	const answers = new Map()
	for (const [id, judgement] of Object.entries(judgements)) {
		for (const other of [...(judgement.beats || []), ...(judgement.ties || [])]) {
			answered.add(`${id} ${other}`).add(`${other} ${id}`)
			answers.set(id, (answers.get(id) || 0) + 1)
			answers.set(other, (answers.get(other) || 0) + 1)
		}
	}
	const levels = new Map()
	for (const type of types) {
		for (const card of pool[type].items) {
			const judgement = judgements[card.id]
			const rating = ratings.effectiveRating(judgement)
			if (rating == null || judgement.holdout) continue
			const key = `${type} ${rating}`
			if (!levels.has(key)) levels.set(key, [])
			levels.get(key).push(card)
		}
	}
	const load = (cards) => cards.reduce((sum, card) => sum + (answers.get(card.id) || 0), 0) / cards.length
	const ordered = [...levels.values()].filter((cards) => cards.length >= 2).sort((a, b) => load(a) - load(b))
	for (const cards of ordered) {
		const byAnswers = [...cards].sort((a, b) => (answers.get(a.id) || 0) - (answers.get(b.id) || 0))
		for (const [index, first] of byAnswers.entries()) {
			const second = byAnswers.slice(index + 1).find((card) => !answered.has(`${first.id} ${card.id}`))
			if (second) return { id: `pair:${first.id}:${second.id}`, type: first.type, pair: [first, second] }
		}
	}
	return null
}

// Calls run one at a time so that two open pages cannot fetch the same TMDB page twice.
let queue = Promise.resolve()

// Watched titles come first, in the given order, then the TMDB pool.
// In the pool, titles that another profile has rated come first.
function nextCards({ tmdbClient, profile, types, count, watched = [] }) {
	const run = queue.then(async () => {
		const judged = new Set(Object.keys(ratings.forProfile(profile)))
		const firstCards = watched
			.filter((item) => types.includes(item.type) && !judged.has(item.id))
			.slice(0, count)
			.map(watchedCard)
		for (const card of firstCards) judged.add(card.id)
		const poolCount = count - firstCards.length

		const pool = cache.read(POOL_FILE) || emptyPool()
		let changed = false
		for (const type of types) {
			if (await topUp(tmdbClient, pool, type, judged, poolCount)) changed = true
		}
		if (changed) cache.write(POOL_FILE, pool)

		const cards = [...firstCards, ...pickCards(pool, judged, types, poolCount, seenByOthers(profile))]
		const again = cards.length >= RERATE_POSITION && rerateCard(pool, types, ratings.forProfile(profile))
		if (again) cards.splice(RERATE_POSITION, 0, again)
		const pair = cards.length >= RERATE_POSITION && pairCard(pool, types, ratings.forProfile(profile))
		if (pair) cards.splice(PAIR_POSITION, 0, pair)
		return cards
	})
	queue = run.catch(() => {})
	return run
}

// Titles the profile rated, per type and score, most-voted first. The rating bar shows
// them as anchors ("your other 7s"), so a score keeps the same meaning over time.
// Only titles from the TMDB pool count, because they are the best known.
function ratingAnchors(profile, perScore = ANCHORS_PER_SCORE) {
	const judgements = ratings.forProfile(profile)
	const pool = cache.read(POOL_FILE) || emptyPool()
	const anchors = {}
	for (const type of Object.keys(TMDB_TYPE)) {
		anchors[type] = {}
		for (const card of pool[type].items) {
			const rating = ratings.effectiveRating(judgements[card.id])
			if (rating == null) continue
			const score = Math.round(rating)
			const list = anchors[type][score] ||= []
			if (list.length < perScore) list.push({ id: card.id, name: card.name, year: card.year })
		}
	}
	return anchors
}

module.exports = { nextCards, pickCards, ratingAnchors, rerateCard, pairCard, TYPES: Object.keys(TMDB_TYPE) }
