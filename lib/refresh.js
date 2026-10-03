const stremioApi = require('./stremioApi')
const recommend = require('./recommend')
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

// What the /rate page shows about the last refresh. `errors` lists the
// parts that failed, so a failure is not mistaken for "still running".
const status = { running: false, scheduled: false, finishedAt: null, errors: [] }

let inFlight = null
let pending = null

async function run(log) {
	const authKey = await getAuthKey()
	log('Fetching Stremio library...')
	const libraryItems = await stremioApi.fetchLibrary(authKey)
	log(`${libraryItems.length} library items total`)

	// The engine catalogs do not depend on TMDB, so a TMDB failure does not stop them, and the reverse.
	await engine.refreshPicks({ libraryItems, log }).catch((err) => {
		status.errors.push(`engine: ${err.message}`)
		log(`engine picks failed: ${err.message}`)
	})

	if (!process.env.TMDB_API_KEY) throw new Error('Set TMDB_API_KEY in .env')
	const metas = await recommend.buildRecommendations({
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
}

// De-duped: a caller during an in-progress refresh gets the same promise
// instead of kicking off a second, wasteful pass over the TMDB API.
function refresh(log = console.log) {
	if (inFlight) return inFlight

	status.running = true
	status.errors = []
	const finish = () => {
		status.running = false
		status.finishedAt = new Date().toISOString()
		inFlight = null
	}
	// The status is final when the returned promise settles.
	inFlight = run(log).then(
		(data) => {
			finish()
			return data
		},
		(err) => {
			status.errors.push(err.message)
			finish()
			throw err
		}
	)
	return inFlight
}

// Refreshes once, `delayMs` after the last call. A rating session thus
// causes one rebuild when it ends, not one rebuild per rating.
function refreshSoon(delayMs, log = console.log) {
	clearTimeout(pending)
	status.scheduled = true
	pending = setTimeout(() => {
		pending = null
		status.scheduled = false
		refresh(log).catch((err) => log(`recommendation refresh failed: ${err.message}`))
	}, delayMs)
	pending.unref()
}

function refreshStatus() {
	return { ...status, errors: [...status.errors] }
}

module.exports = { refresh, refreshSoon, refreshStatus, getAuthKey }
