const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const { useTempCache } = require('./tempCache')

useTempCache()
process.env.STREMIO_AUTH_KEY = 'test-key'
const stremioApi = require('../lib/stremioApi')
const engine = require('../lib/engine')
const { refresh, refreshSoon, refreshStatus } = require('../lib/refresh')

const quiet = () => {}
const tick = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
let calls

beforeEach(() => {
	calls = { engine: 0 }
	stremioApi.fetchLibrary = async () => []
	engine.refreshPicks = async () => { calls.engine += 1 }
})

test('a successful refresh ends with no errors', async () => {
	const pending = refresh(quiet)
	assert.equal(refreshStatus().running, true)
	await pending

	const status = refreshStatus()
	assert.equal(status.running, false)
	assert.deepEqual(status.errors, [])
	assert.ok(status.finishedAt)
})

test('an engine failure is reported', async () => {
	engine.refreshPicks = async () => { throw new Error('uv missing') }
	await assert.rejects(refresh(quiet), /uv missing/)

	assert.deepEqual(refreshStatus().errors, ['uv missing'])
	assert.equal(refreshStatus().running, false)
})

test('concurrent refreshes share one run', async () => {
	await Promise.all([refresh(quiet), refresh(quiet)])
	assert.equal(calls.engine, 1)
})

test('refreshSoon runs once, after the last of several calls', async () => {
	refreshSoon(80, quiet)
	await tick(25)
	refreshSoon(80, quiet)
	assert.equal(refreshStatus().scheduled, true)
	await tick(25)
	assert.equal(calls.engine, 0)
	await tick(110)

	assert.equal(calls.engine, 1)
	assert.equal(refreshStatus().scheduled, false)
})
