const stremioApi = require('./stremioApi')
const { buildRecommendations } = require('./recommend')
const cache = require('./cache')
const ratings = require('./ratings')
const engine = require('./engine')

async function getAuthKey() {
	if (process.env.STREMIO_AUTH_KEY) return process.env.STREMIO_AUTH_KEY
	if (process.env.STREMIO_EMAIL && process.env.STREMIO_PASSWORD) {
		return stremioApi.login(process.env.STREMIO_EMAIL, process.env.STREMIO_PASSWORD)
	}
	throw new Error('Set STREMIO_AUTH_KEY (or STREMIO_EMAIL + STREMIO_PASSWORD) in .env')
}

let inFlight = null

// De-duped: a caller during an in-progress refresh gets the same promise
// instead of kicking off a second, wasteful pass over the TMDB API.
function refresh(log = console.log) {
	if (inFlight) return inFlight

	inFlight = (async () => {
		const authKey = await getAuthKey()
		log('Fetching Stremio library...')
		const libraryItems = await stremioApi.fetchLibrary(authKey)
		log(`${libraryItems.length} library items total`)

		// The engine catalogs do not depend on TMDB, so a TMDB failure does not stop them, and the reverse.
		await engine.refreshPicks({ libraryItems, log }).catch((err) => log(`engine picks failed: ${err.message}`))

		if (!process.env.TMDB_API_KEY) throw new Error('Set TMDB_API_KEY in .env')
		const metas = await buildRecommendations({
			libraryItems,
			tmdbApiKey: process.env.TMDB_API_KEY,
			historyDays: Number(process.env.HISTORY_DAYS) || 365,
			minPerGenre: Number(process.env.MIN_PER_GENRE) || 10,
			maxPerType: Number(process.env.MAX_PER_TYPE) || 150,
			ratings: ratings.householdRatings(),
			log
		})

		const data = {
			updatedAt: new Date().toISOString(),
			movies: metas.filter((m) => m.type === 'movie'),
			series: metas.filter((m) => m.type === 'series')
		}
		cache.write('recommendations.json', data)
		log(`Wrote ${metas.length} recommendations to cache`)
		return data
	})()

	// .finally()'s own returned promise re-rejects and would otherwise be
	// unobserved (the real rejection is handled via the `inFlight` we return).
	inFlight.finally(() => {
		inFlight = null
	}).catch(() => {})

	return inFlight
}

module.exports = { refresh, getAuthKey }
