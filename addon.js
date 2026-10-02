const { addonBuilder } = require('stremio-addon-sdk')
const cache = require('./lib/cache')
const { MOVIE_GENRE_NAMES, TV_GENRE_NAMES } = require('./lib/genres')

const manifest = {
	id: 'community.dashboard',
	version: '0.1.0',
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
		}
	],
	behaviorHints: {
		configurable: false
	}
}

const builder = new addonBuilder(manifest)

builder.defineCatalogHandler(({ id, extra }) => {
	const data = cache.read('recommendations.json')
	if (!data) return Promise.resolve({ metas: [] })

	let metas = (id === 'dashboard-movies' ? data.movies : id === 'dashboard-series' ? data.series : []) || []

	if (extra && extra.genre) {
		metas = metas.filter((m) => (m.genres || []).includes(extra.genre))
	}

	return Promise.resolve({ metas })
})

module.exports = builder.getInterface()
