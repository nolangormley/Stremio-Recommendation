const stremioApi = require('./stremioApi')
const engine = require('./engine')

let loginPromise = null

async function getAuthKey() {
	if (process.env.STREMIO_AUTH_KEY) return process.env.STREMIO_AUTH_KEY
	if (process.env.STREMIO_EMAIL && process.env.STREMIO_PASSWORD) {
		if (!loginPromise) {
			loginPromise = stremioApi.login(process.env.STREMIO_EMAIL, process.env.STREMIO_PASSWORD).catch((err) => {
				loginPromise = null
				throw err
			})
		}
		return loginPromise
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

	return engine.refreshPicks({ libraryItems, log })
}

// De-duped: a caller during an in-progress refresh gets the same promise
// instead of a second engine run.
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
