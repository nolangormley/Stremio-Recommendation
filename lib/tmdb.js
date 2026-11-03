const BASE = 'https://api.themoviedb.org/3'

// Accepts either the classic v3 API key or a v4 Read Access Token (a JWT) —
// TMDB serves the same v3-shaped endpoints for both, as long as a JWT is sent
// as a Bearer token rather than the `api_key` query param.
function client(apiKey) {
	const isV4Token = apiKey.split('.').length === 3

	async function get(path, params = {}) {
		const url = new URL(BASE + path)
		if (!isV4Token) url.searchParams.set('api_key', apiKey)
		for (const [key, value] of Object.entries(params)) url.searchParams.set(key, value)

		const res = await fetch(url, {
			headers: isV4Token ? { Authorization: `Bearer ${apiKey}` } : undefined
		})
		if (!res.ok) throw new Error(`TMDB ${path} failed: ${res.status}`)
		return res.json()
	}

	return {
		findByImdbId: (imdbId) => get(`/find/${imdbId}`, { external_source: 'imdb_id' }),
		recommendations: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/recommendations`),
		similar: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/similar`),
		externalIds: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/external_ids`),
		discover: (tmdbType, params) => get(`/discover/${tmdbType}`, params),
		videos: (tmdbType, tmdbId) => get(`/${tmdbType}/${tmdbId}/videos`),
		searchMulti: (query) => get('/search/multi', { query, include_adult: 'false' }),
		details: (tmdbType, tmdbId, append) => get(`/${tmdbType}/${tmdbId}`, { append_to_response: append })
	}
}

module.exports = { client }
