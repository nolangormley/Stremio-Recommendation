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
fs.writeFileSync(path.join(cacheDir, 'recommendations.json'), JSON.stringify({
	movies: [{ id: 'tt5', type: 'movie', name: 'Old', genres: ['Drama'] }],
	series: []
}))
const addon = require('../addon')

test('the manifest has engine catalogs for each profile and the household', () => {
	const ids = addon.manifest.catalogs.map((catalog) => catalog.id)
	assert.ok(ids.includes('dashboard-movies'))
	for (const id of ['graph-movie-profile-alex', 'graph-series-profile-sam', 'graph-movie-household']) assert.ok(ids.includes(id), id)
})

test('engine catalogs serve the engine picks', async () => {
	const { metas } = await addon.get('catalog', 'movie', 'graph-movie-profile-alex', {})
	assert.deepEqual(metas.map((meta) => meta.id), ['tt1'])
})

test('the TMDB catalogs still work', async () => {
	const { metas } = await addon.get('catalog', 'movie', 'dashboard-movies', { genre: 'Drama' })
	assert.deepEqual(metas.map((meta) => meta.id), ['tt5'])
})
