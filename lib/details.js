const cache = require('./cache')
const { FILES } = require('./constants')

const FILE = FILES.CARD_DETAILS
const TMDB_RESULTS = { movie: 'movie_results', series: 'tv_results' }
const TMDB_TYPES = { movie: 'movie', series: 'tv' }
const VIDEO_TYPE_ORDER = ['Trailer', 'Teaser']

// The YouTube key of the best trailer: an official English trailer first,
// then any trailer, then a teaser. Null when there is none.
function pickTrailer(videos) {
	// Lower is better: the video type matters most, then "official", then English.
	const rank = (video) => VIDEO_TYPE_ORDER.indexOf(video.type) * 4 + (video.official ? 0 : 2) + (video.iso_639_1 === 'en' ? 0 : 1)
	const candidates = videos
		.filter((video) => video.site === 'YouTube' && VIDEO_TYPE_ORDER.includes(video.type))
		.sort((a, b) => rank(a) - rank(b))
	return candidates[0]?.key || null
}

// Rotten Tomatoes has no public API and its URLs cannot be derived from a
// title, so the link opens its search.
function links(card) {
	return {
		imdb: `https://www.imdb.com/title/${card.id}/`,
		rottenTomatoes: `https://www.rottentomatoes.com/search?search=${encodeURIComponent(card.name)}`
	}
}

async function fetchDetails(card, tmdbClient) {
	const found = await tmdbClient.findByImdbId(card.id)
	const match = found[TMDB_RESULTS[card.type]]?.[0]
	if (!match) return { overview: '', trailer: null }
	const { results = [] } = await tmdbClient.videos(TMDB_TYPES[card.type], match.id)
	return { overview: match.overview || '', trailer: pickTrailer(results) }
}

// Cache updates run one at a time, so concurrent requests do not overwrite
// entries that another request just added.
let queue = Promise.resolve()

// Adds the TMDB overview, the trailer's YouTube key, and external links to
// each card. Details are cached, so each title is fetched once. Entries
// cached before trailers existed have no `trailer` key and are fetched again.
function withDetails(cards, tmdbClient) {
	const run = queue.then(async () => {
		const details = cache.read(FILE) || {}
		const missing = cards.filter((card) => details[card.id]?.trailer === undefined)
		if (missing.length) {
			await Promise.all(missing.map(async (card) => {
				try {
					details[card.id] = await fetchDetails(card, tmdbClient)
				} catch {
					// Details are optional; the next request tries again.
				}
			}))
			cache.write(FILE, details)
		}
		return cards.map((card) => ({
			...card,
			overview: details[card.id]?.overview || '',
			trailer: details[card.id]?.trailer ?? null,
			links: links(card)
		}))
	})
	queue = run.catch(() => {})
	return run
}

module.exports = { withDetails, pickTrailer, links }
