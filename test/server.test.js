const { test, before, after } = require('node:test')
const assert = require('node:assert/strict')
const { useTempCache } = require('./tempCache')

useTempCache()
const ratings = require('../lib/ratings')
ratings.createProfile('alex')
const { createServer } = require('../lib/server')

let server
let base
before(async () => {
	server = createServer(require('../addon')).listen(0, '127.0.0.1')
	await new Promise((resolve) => server.once('listening', resolve))
	base = `http://127.0.0.1:${server.address().port}`
})
after(() => server.close())

async function post(pathname, body) {
	const res = await fetch(base + pathname, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
	return { status: res.status, data: await res.json() }
}

test('POST /api/ratings saves a judgement, and undo puts the earlier one back', async () => {
	const want = (await post('/api/ratings', { profile: 'alex', id: 'tt1', verdict: 'want' })).data
	assert.equal(want.verdict, 'want')
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt1', rating: 8 })).data.rating, 8)

	assert.deepEqual((await post('/api/ratings', { profile: 'alex', id: 'tt1', undo: true })).data, want)
	assert.deepEqual(ratings.forProfile('alex').tt1, want)

	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt1', undo: true })).data, null)
	assert.deepEqual(ratings.forProfile('alex'), {})
})

test('POST /api/ratings preserves a live want on pass and stores the test-set marker', async () => {
	const want = (await post('/api/ratings', { profile: 'alex', id: 'tt10', verdict: 'want', source: 'live' })).data
	const passed = (await post('/api/ratings', { profile: 'alex', id: 'tt10', verdict: 'pass', source: 'live' })).data
	assert.equal(passed.verdict, 'want')
	assert.equal(passed.source, 'live')
	assert.equal(passed.ratedAt, want.ratedAt)
	assert.equal(typeof passed.passAt, 'string')
	assert.equal(passed.testSet, undefined)

	const undone = (await post('/api/ratings', { profile: 'alex', id: 'tt10', undo: true })).data
	assert.deepEqual(undone, want)

	const marked = (await post('/api/ratings', { profile: 'alex', id: 'tt11', verdict: 'loved', holdout: true, testSet: true })).data
	assert.equal(marked.holdout, true)
	assert.equal(marked.testSet, true)
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt11', verdict: 'loved', source: 'tv' })).status, 400)
})

test('POST /api/ratings rejects an unknown profile and a missing or invalid id', async () => {
	assert.equal((await post('/api/ratings', { profile: 'ghost', id: 'tt1', rating: 8 })).status, 400)
	assert.equal((await post('/api/ratings', { profile: 'alex', rating: 8 })).status, 400)
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'not-an-id', rating: 8 })).status, 400)
})

test('POST endpoints reject malformed IMDb ids and attribute unknown warning profiles to the household', async () => {
	assert.equal((await post('/api/formats', { profile: 'alex', id: 'x', format: 'drop_in' })).status, 400)
	assert.equal((await post('/api/comparisons', { profile: 'alex', first: 'x', second: 'tt2', outcome: 'first' })).status, 400)
	assert.equal((await post('/api/warnings', { id: 'x', level: 'rape' })).status, 400)
	const saved = await post('/api/warnings', { id: 'tt99', level: 'rape', profile: 'ghost' })
	assert.equal(saved.status, 200)
	assert.equal(saved.data.by, 'household')
})

test('POST /api/ratings rejects an empty or misspelled judgement without clearing the stored one', async () => {
	await post('/api/ratings', { profile: 'alex', id: 'tt2', rating: 6 })
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt2' })).status, 400)
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt2', raitng: 9 })).status, 400)
	assert.equal((await post('/api/ratings', { profile: 'alex', id: 'tt2', unseen: false })).status, 400)
	assert.equal(ratings.forProfile('alex').tt2.rating, 6)
})

test('POST /api/comparisons requires an explicit outcome and keeps the stored answer', async () => {
	await post('/api/ratings', { profile: 'alex', id: 'tt3', rating: 7 })
	await post('/api/ratings', { profile: 'alex', id: 'tt4', rating: 7 })
	assert.equal((await post('/api/comparisons', { profile: 'alex', first: 'tt3', second: 'tt4', outcome: 'first' })).status, 200)
	assert.equal((await post('/api/comparisons', { profile: 'alex', first: 'tt3', second: 'tt4' })).status, 400)
	assert.deepEqual(ratings.forProfile('alex').tt3.beats, ['tt4'])
	assert.equal((await post('/api/comparisons', { profile: 'alex', first: 'tt3', second: 'tt4', outcome: null })).status, 200)
	assert.equal(ratings.forProfile('alex').tt3.beats, undefined)
})
