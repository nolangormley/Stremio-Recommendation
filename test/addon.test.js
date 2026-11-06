const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
fs.writeFileSync(path.join(cacheDir, 'ratings.json'), JSON.stringify({ profiles: { alex: {}, sam: {} } }))
fs.writeFileSync(path.join(cacheDir, 'engine-picks.json'), JSON.stringify({
	profiles: { alex: { movie: [{ id: 'tt1', name: 'One', year: 2001, score: 1, because: ['Seed'] }], series: [] }, sam: { movie: [], series: [] } },
	household: { movie: [], series: [] }
}))
const addon = require('../addon')

test('the manifest has the engine catalogs for each profile and the household, then the search catalogs', () => {
	const ids = addon.manifest.catalogs.map((catalog) => catalog.id)
	assert.equal(ids.length, 15)
	assert.deepEqual(ids.slice(-2), ['similar-movie', 'similar-series'])
	for (const id of ['graph-movie-profile-alex', 'graph-series-profile-sam', 'graph-movie-household', 'graph-because-movie-profile-alex']) assert.ok(ids.includes(id), id)
})

test('engine catalogs serve the engine picks', async () => {
	const { metas } = await addon.get('catalog', 'movie', 'graph-movie-profile-alex', {})
	assert.deepEqual(metas.map((meta) => meta.id), ['tt1'])
})

test('an unknown catalog is empty', async () => {
	const { metas } = await addon.get('catalog', 'movie', 'dashboard-movies', {})
	assert.deepEqual(metas, [])
})
