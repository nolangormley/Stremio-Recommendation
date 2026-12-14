const { readJson } = require('./http')

const API_URL = 'https://api.strem.io/api'
const TIMEOUT_MS = 20 * 1000
// The rating pages ask for the library with each batch of cards. One answer
// serves all of them for this long.
const LIBRARY_TTL_MS = 60 * 1000

async function apiRequest(method, params = {}) {
	const res = await fetch(`${API_URL}/${method}`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(params),
		signal: AbortSignal.timeout(TIMEOUT_MS)
	})
	const body = await readJson(res, `Stremio ${method}`)
	if (body.error) throw new Error(body.error.message || JSON.stringify(body.error))
	if (!body.result) throw new Error(`no result from ${method}`)
	return body.result
}

async function login(email, password) {
	const result = await apiRequest('login', { email, password })
	return result.authKey
}

// collection "libraryItem", ids:[] + all:true returns the full library in one call
async function fetchLibrary(authKey) {
	return apiRequest('datastoreGet', {
		authKey,
		collection: 'libraryItem',
		ids: [],
		all: true
	})
}

let recent = null

// The library from at most LIBRARY_TTL_MS ago. Calls during a fetch share
// it, and a failed fetch is not kept.
function fetchRecentLibrary(authKey, now = Date.now()) {
	if (!recent || recent.authKey !== authKey || now - recent.at >= LIBRARY_TTL_MS) {
		const entry = { authKey, at: now, library: fetchLibrary(authKey) }
		recent = entry
		entry.library.catch(() => {
			if (recent === entry) recent = null
		})
	}
	return recent.library
}

module.exports = { login, fetchLibrary, fetchRecentLibrary, LIBRARY_TTL_MS }
