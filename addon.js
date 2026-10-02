const { addonBuilder } = require('stremio-addon-sdk')
const cache = require('./lib/cache')
const engine = require('./lib/engine')
const ratings = require('./lib/ratings')
const { MOVIE_GENRE_NAMES, TV_GENRE_NAMES } = require('./lib/genres')

// The engine catalogs come from the profiles that exist at startup. A new
// profile needs a restart, and Stremio must reinstall the addon to see it.
const manifest = {
	id: 'community.dashboard',
	version: '0.2.0',
	name: 'Dashboard',
	description: 'Because you watched... a Stremio catalog of titles similar to what you watched in the last year',
	// Local dev only — swap for a real logo before publishing.
	logo: 'https://dl.strem.io/addon-logo.png',
	resources: ['catalog'],
	types: ['movie', 'series'],
	catalogs: [
		{
			type: 'movie',
			id: 'dashboard-movies',
			name: 'Because You Watched',
			extra: [{ name: 'genre', isRequired: false, options: MOVIE_GENRE_NAMES }]
		},
		{
			type: 'series',
			id: 'dashboard-series',
			name: 'Because You Watched',
			extra: [{ name: 'genre', isRequired: false, options: TV_GENRE_NAMES }]
		},
		...engine.catalogsFor(ratings.listProfiles())
	],
	behaviorHints: {
		configurable: false
	}
}

const builder = new addonBuilder(manifest)

builder.defineCatalogHandler(({ id, extra }) => {
	const engineMetas = engine.metasFor(id, cache.read(engine.PICKS_FILE))
	if (engineMetas) return Promise.resolve({ metas: engineMetas })

	const data = cache.read('recommendations.json')
	if (!data) return Promise.resolve({ metas: [] })

	let metas = (id === 'dashboard-movies' ? data.movies : id === 'dashboard-series' ? data.series : []) || []

	if (extra && extra.genre) {
		metas = metas.filter((m) => (m.genres || []).includes(extra.genre))
	}

	return Promise.resolve({ metas })
})

module.exports = builder.getInterface()
