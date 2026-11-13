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

test('POST /api/ratings rejects an unknown profile and a missing id', async () => {
	assert.equal((await post('/api/ratings', { profile: 'ghost', id: 'tt1', rating: 8 })).status, 400)
	assert.equal((await post('/api/ratings', { profile: 'alex', rating: 8 })).status, 400)
})
