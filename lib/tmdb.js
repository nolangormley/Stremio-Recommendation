const { readJson } = require('./http')

const BASE = 'https://api.themoviedb.org/3'
const TIMEOUT_MS = 15 * 1000

// Accepts either the classic v3 API key or a v4 Read Access Token (a JWT) —
// TMDB serves the same v3-shaped endpoints for both, as long as a JWT is sent
// as a Bearer token rather than the `api_key` query param.
function client(apiKey) {
	if (!apiKey) throw new Error('TMDB_API_KEY is not set. Add it to .env.')
	const isV4Token = apiKey.split('.').length === 3

	async function get(path, params = {}) {
		const url = new URL(BASE + path)
		if (!isV4Token) url.searchParams.set('api_key', apiKey)
		for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value)

		const res = await fetch(url, {
			headers: isV4Token ? { Authorization: `Bearer ${apiKey}` } : undefined,
			signal: AbortSignal.timeout(TIMEOUT_MS)
		})
		return readJson(res, `TMDB ${path}`)
	}

	return {
		findByImdbId: (imdbId) => get(`/find/${imdbId}`, { external_source: 'imdb_id' }),
		externalIds: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/external_ids`),
		discover: (tmdbType, params) => get(`/discover/${tmdbType}`, params),
		videos: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/videos`),
		searchMulti: (query) => get('/search/multi', { query, include_adult: 'false' }),
		details: (tmdbType, tmdbId, append) => get(`/${tmdbType}/${tmdbId}`, { append_to_response: append })
	}
}

module.exports = { client }
