const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const { useTempCache } = require('./tempCache')

useTempCache()
process.env.STREMIO_AUTH_KEY = 'test-key'
process.env.TMDB_API_KEY = 'test-tmdb'
const stremioApi = require('../lib/stremioApi')
const recommend = require('../lib/recommend')
const engine = require('../lib/engine')
const { refresh, refreshSoon, refreshStatus } = require('../lib/refresh')

const quiet = () => {}
const tick = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
let calls

beforeEach(() => {
	calls = { engine: 0, tmdb: 0 }
	stremioApi.fetchLibrary = async () => []
	engine.refreshPicks = async () => { calls.engine += 1 }
	recommend.buildRecommendations = async () => { calls.tmdb += 1; return [] }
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

test('a TMDB failure is reported, and the engine picks still refresh', async () => {
	recommend.buildRecommendations = async () => { throw new Error('TMDB 503') }
	await assert.rejects(refresh(quiet), /TMDB 503/)

	assert.equal(calls.engine, 1)
	assert.deepEqual(refreshStatus().errors, ['TMDB 503'])
	assert.equal(refreshStatus().running, false)
})

test('an engine failure is reported, and the TMDB rows still refresh', async () => {
	engine.refreshPicks = async () => { throw new Error('uv missing') }
	await refresh(quiet)

	assert.equal(calls.tmdb, 1)
	assert.deepEqual(refreshStatus().errors, ['engine: uv missing'])
})

test('concurrent refreshes share one run', async () => {
	await Promise.all([refresh(quiet), refresh(quiet)])
	assert.equal(calls.engine, 1)
})

test('refreshSoon runs once, after the last of several calls', async () => {
	refreshSoon(30, quiet)
	await tick(15)
	refreshSoon(30, quiet)
	assert.equal(refreshStatus().scheduled, true)
	await tick(15)
	assert.equal(calls.engine, 0)
	await tick(40)

	assert.equal(calls.engine, 1)
	assert.equal(refreshStatus().scheduled, false)
})
