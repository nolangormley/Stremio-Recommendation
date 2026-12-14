const { addonBuilder } = require('stremio-addon-sdk')
const cache = require('./lib/cache')
const engine = require('./lib/engine')
const ratings = require('./lib/ratings')
const similar = require('./lib/similar')
const { MANIFEST_CONFIG, warningSettings } = require('./lib/addonConfig')

// The engine catalogs come from the profiles that exist at startup. A new
// profile needs a restart, and Stremio must reinstall the addon to see it.
const manifest = {
	id: 'community.dashboard',
	version: '0.7.0',
	name: 'Dashboard',
	description: 'Personal picks from the household graph engine, one row per profile and kind',
	// Local dev only — swap for a real logo before publishing.
	logo: 'https://dl.strem.io/addon-logo.png',
	resources: ['catalog'],
	types: ['movie', 'series'],
	catalogs: [...engine.catalogsFor(ratings.listProfiles()), ...similar.SEARCH_CATALOGS],
	config: MANIFEST_CONFIG,
	behaviorHints: {
		configurable: true
	}
}

const builder = new addonBuilder(manifest)

builder.defineCatalogHandler(async ({ id, extra, config }) => {
	const settings = warningSettings(config)
	return { metas: (await similar.searchMetas(id, extra, settings)) ?? engine.metasFor(id, cache.read(engine.PICKS_FILE), new Date(), settings, extra) ?? [] }
})

module.exports = builder.getInterface()
