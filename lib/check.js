const cache = require('./cache')
const { matchingKeywords } = require('./contentWarnings')
const ddd = require('./ddd')
const ucm = require('./ucm')
const { withWarningSources } = require('./warningSources')
const { links } = require('./details')
const { FILES } = require('./constants')

const FILE = FILES.CHECK_DETAILS
const MAX_RESULTS = 8
const MAX_QUERY_LENGTH = 100
// TMDB keywords change seldom; an entry is fetched again after this many days.
const CACHE_DAYS = 30
const KINDS = { movie: 'movie', tv: 'series' }
const POSTER_BASE = 'https://image.tmdb.org/t/p/w185'

function parseQuery(raw) {
	const query = typeof raw === 'string' ? raw.trim() : ''
	if (!query || query.length > MAX_QUERY_LENGTH) return { error: `q must be 1-${MAX_QUERY_LENGTH} characters` }
	return { query }
}

// Movie details list keywords as `keywords.keywords`, TV details as `keywords.results`.
async function fetchEntry(tmdbClient, tmdbType, tmdbId) {
	const data = await tmdbClient.details(tmdbType, tmdbId, 'keywords,external_ids')
	const keywords = (data.keywords?.keywords || data.keywords?.results || []).map((keyword) => keyword.name)
	return {
		imdbId: data.imdb_id || data.external_ids?.imdb_id || null,
		keywords,
		fetchedAt: new Date().toISOString()
	}
}

function isFresh(entry, now) {
	return entry && now - Date.parse(entry.fetchedAt) < CACHE_DAYS * 24 * 60 * 60 * 1000
}

function toCard(hit, entry) {
	const type = KINDS[hit.media_type]
	const name = hit.title || hit.name
	const date = hit.release_date || hit.first_air_date || ''
	const id = entry?.imdbId || null
	return {
		id,
		tmdbId: hit.id,
		type,
		name,
		year: Number.parseInt(date.slice(0, 4), 10) || null,
		overview: hit.overview || '',
		poster: hit.poster_path ? POSTER_BASE + hit.poster_path : null,
		// Null when TMDB could not be asked; 0 when it has no keywords for the title.
		keywordsChecked: entry ? entry.keywords.length : null,
		keywords: entry ? matchingKeywords(entry.keywords) : [],
		links: id ? links({ id, name }) : null
	}
}

// Unconsenting Media and DDD replace the keyword warnings where they decide, and a household label replaces all.
// `ddd` is null until the title was looked up on DDD; `ucm` is null before the first sync.
function withSources(card) {
	const hasId = Boolean(card.id)
	return {
		...withWarningSources([card])[0],
		ddd: hasId ? ddd.dddStatus(ddd.readRecord(card.id)) : null,
		ucm: hasId ? ucm.ucmStatus(ucm.readRecord(card.id)) : null
	}
}

// Cache updates run one at a time, so concurrent searches do not overwrite
// entries that another search just added.
let queue = Promise.resolve()

// Searches TMDB by name (movies and series, any year, also outside the
// engine's pool) and flags each result from its TMDB keywords, Unconsenting
// Media entries and cached DDD votes. With `lookUpDdd`, it first fetches DDD
// votes for results without a cached record (the page asks for this in a
// second request, so the TMDB answer shows at once).
async function checkTitles(query, tmdbClient, { now = Date.now(), lookUpDdd = false, fetchDdd = ddd.fetchTitles } = {}) {
	const { results = [] } = await tmdbClient.searchMulti(query)
	const hits = results.filter((hit) => KINDS[hit.media_type]).slice(0, MAX_RESULTS)
	const keyOf = (hit) => `${hit.media_type}:${hit.id}`
	const update = queue.then(async () => {
		const entries = cache.read(FILE) || {}
		const missing = hits.filter((hit) => !isFresh(entries[keyOf(hit)], now))
		if (missing.length) {
			await Promise.all(missing.map(async (hit) => {
				try {
					entries[keyOf(hit)] = await fetchEntry(tmdbClient, hit.media_type, hit.id)
				} catch {
					// The card shows "not checked"; the next search tries again.
				}
			}))
			cache.write(FILE, entries)
		}
		return hits.map((hit) => toCard(hit, entries[keyOf(hit)]))
	})
	queue = update.catch(() => {})
	const cards = await update
	if (lookUpDdd) {
		const titles = cards.filter((card) => card.id).map((card) => ({ id: card.id, name: card.name, year: card.year, kind: card.type }))
		// A failed lookup leaves `ddd` null, and the page says "not checked".
		await fetchDdd(titles).catch((err) => console.error('DDD lookup failed:', err.message))
	}
	return cards.map(withSources)
}

module.exports = { checkTitles, parseQuery }
