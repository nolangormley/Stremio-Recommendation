const API_URL = 'https://api.strem.io/api'

async function apiRequest(method, params = {}) {
	const res = await fetch(`${API_URL}/${method}`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(params)
	})
	const body = await res.json()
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

module.exports = { login, fetchLibrary }
