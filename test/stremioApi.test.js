const { test, beforeEach, afterEach } = require('node:test')
const assert = require('node:assert/strict')
const stremioApi = require('../lib/stremioApi')

const realFetch = globalThis.fetch
let calls
let fail

beforeEach(() => {
	calls = 0
	fail = false
	globalThis.fetch = async () => {
		calls += 1
		if (fail) throw new Error('network down')
		return { json: async () => ({ result: [{ _id: `tt${calls}` }] }) }
	}
})
afterEach(() => { globalThis.fetch = realFetch })

test('fetchRecentLibrary fetches once for calls inside the time limit', async () => {
	const start = 1_000_000
	const [first, second] = await Promise.all([stremioApi.fetchRecentLibrary('key-a', start), stremioApi.fetchRecentLibrary('key-a', start + 1)])
	assert.deepEqual(first, [{ _id: 'tt1' }])
	assert.equal(second, first)
	assert.equal(calls, 1)

	assert.deepEqual(await stremioApi.fetchRecentLibrary('key-a', start + stremioApi.LIBRARY_TTL_MS), [{ _id: 'tt2' }])
	assert.equal(calls, 2)
})

test('fetchRecentLibrary fetches again for another account', async () => {
	const start = 2_000_000
	await stremioApi.fetchRecentLibrary('key-b', start)
	await stremioApi.fetchRecentLibrary('key-c', start)
	assert.equal(calls, 2)
})

test('fetchRecentLibrary does not keep a failed fetch', async () => {
	const start = 3_000_000
	fail = true
	await assert.rejects(stremioApi.fetchRecentLibrary('key-d', start), /network down/)
	fail = false
	assert.deepEqual(await stremioApi.fetchRecentLibrary('key-d', start + 1), [{ _id: 'tt2' }])
})
