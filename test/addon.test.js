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
fs.writeFileSync(path.join(cacheDir, 'ucm.json'), JSON.stringify({
	fetched_at: new Date().toISOString(),
	items: { tt1: { imdb_id: 'tt1', ucm_id: 1, flags: ['sexual_harassment'], url: 'https://www.unconsentingmedia.org/items/1' } }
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

test('the manifest offers a setting per warning source and category on a Configure page', () => {
	assert.equal(addon.manifest.behaviorHints.configurable, true)
	const keys = addon.manifest.config.map((field) => field.key)
	assert.deepEqual(keys.slice(0, 3), ['use_ucm', 'use_ddd', 'use_tmdb'])
	for (const key of ['ucm_sexual_harassment', 'ddd_explicit', 'tmdb_rape']) assert.ok(keys.includes(key), key)
})

test('the install settings decide the warnings of the rows', async () => {
	const metasWith = async (config) => (await addon.get('catalog', 'movie', 'graph-movie-profile-alex', {}, config)).metas[0]
	assert.equal((await metasWith({})).description, 'Because you liked Seed.')
	assert.equal((await metasWith({ ucm_sexual_harassment: 'No warning' })).description, 'Because you liked Seed.')
	const flagged = await metasWith({ ucm_sexual_harassment: 'Implied' })
	assert.match(flagged.description, /^Warning: implied or mentioned rape or sexual assault \(Unconsenting Media: sexual harassment\)\./)
	assert.equal((await metasWith({ ucm_sexual_harassment: 'Implied', use_ucm: 'Ignore' })).description, 'Because you liked Seed.')
})
