const { test, before, after, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const http = require('http')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const ratings = require('../lib/ratings')
const tmdb = require('../lib/tmdb')
const stremioApi = require('../lib/stremioApi')

ratings.createProfile('alex')
ratings.createProfile('sam')

let liveServer
let liveState
let app
let base

function writeJson(name, data) {
	fs.writeFileSync(path.join(cacheDir, name), JSON.stringify(data))
}

function fakeTmdb() {
	return {
		searchMulti: async () => ({
			results: [{ media_type: 'movie', id: 1, title: 'The Accused', release_date: '1988-10-14', poster_path: '/a.jpg', overview: 'A trial.' }]
		}),
		details: async () => ({ imdb_id: 'tt0094608', keywords: { keywords: [{ name: 'rape' }, { name: 'trial' }] } }),
		findByImdbId: async (id) => ({
			movie_results: [{ id: 7, overview: `about ${id}` }],
			tv_results: [{ id: 8, overview: `show ${id}` }]
		}),
		videos: async () => ({ results: [] }),
		discover: async (tmdbType) => ({
			total_pages: 1,
			results: tmdbType === 'movie' ? [{ id: 1, title: 'Movie 1', release_date: '2001-01-01', poster_path: '/m.jpg' }] : []
		}),
		externalIds: async (tmdbType, id) => ({ imdb_id: tmdbType === 'movie' && id === 1 ? 'tt0000001' : null })
	}
}

before(async () => {
	liveState = { failRecommend: false, failSeries: false }
	liveServer = http.createServer((req, res) => {
		let body = ''
		req.on('data', (chunk) => { body += chunk })
		req.on('end', () => {
			const parsed = body ? JSON.parse(body) : {}
			const send = (status, data) => {
				res.writeHead(status, { 'content-type': 'application/json' })
				res.end(JSON.stringify(data))
			}
			if (req.url === '/options') return send(200, { genres: ['Comedy'], vibes: ['tense'] })
			if (req.url === '/recommend') {
				if (liveState.failRecommend) return send(500, { error: 'engine exploded' })
				return send(200, { picks: [{
					id: 'tt1', kind: 'movie', name: 'One', year: 2001, genres: ['Comedy'], runtime: 100, rating: 7.5,
					vibes: [], keywords: ['rape'], format: null, because: ['Seed'], becauseWanted: false, becauseTonight: []
				}] })
			}
			if (req.url === '/series') {
				if (liveState.failSeries) return send(500, { error: 'series exploded' })
				const ids = parsed.ids || []
				return send(200, { series: ids.filter((id) => id.startsWith('tts')).map((id) => ({ id, name: `Show ${id}`, year: 2020 })) })
			}
			if (req.url === '/similar') {
				return send(200, {
					title: { id: parsed.id || 'tt1', kind: parsed.kind || 'movie', name: 'Heat', year: 1995, keywords: [] },
					similar: [{ id: 'tt2', kind: 'movie', name: 'Collateral', year: 2004, link: 'director Michael Mann', keywords: ['sexual abuse'] }]
				})
			}
			send(404, { error: 'not found' })
		})
	})
	await new Promise((resolve) => liveServer.listen(0, '127.0.0.1', resolve))
	process.env.LIVE_ENGINE_PORT = String(liveServer.address().port)
	process.env.STREMIO_AUTH_KEY = 'test-key'
	delete process.env.DDD_API_KEY
	const { createServer } = require('../lib/server')
	app = createServer(require('../addon')).listen(0, '127.0.0.1')
	await new Promise((resolve) => app.once('listening', resolve))
	base = `http://127.0.0.1:${app.address().port}`
})

after(() => {
	app.close()
	liveServer.close()
})

beforeEach(() => {
	liveState.failRecommend = false
	liveState.failSeries = false
	for (const file of ['warning-overrides.json', 'check-details.json', 'test-sets.json', 'format-labels.json', 'deck-pool.json', 'ucm.json', 'ddd']) {
		fs.rmSync(path.join(cacheDir, file), { recursive: true, force: true })
	}
	writeJson('ratings.json', { profiles: { alex: { tts1: { rating: 8 } }, sam: {} } })
	writeJson('engine-picks.json', {
		profiles: {
			alex: {
				movie: [{ id: 'tt1', name: 'One', year: 2001, vibes: [], keywords: ['rape'] }],
				series: [],
				explore: Array.from({ length: 60 }, (_, ii) => ({ id: `tt${100 + ii}`, kind: 'movie', name: `Explore ${ii}`, year: 2000, vibes: [], keywords: [] }))
			},
			sam: { movie: [], series: [], explore: [] }
		},
		keywords: { tt1: ['rape'], tt0000001: ['rape'], tts1: ['rape'] }
	})
	tmdb.client = () => fakeTmdb()
	stremioApi.fetchRecentLibrary = async () => []
})

async function request(pathname, options = {}) {
	const res = await fetch(base + pathname, options)
	const text = await res.text()
	let data = null
	try { data = text ? JSON.parse(text) : null } catch {}
	return { status: res.status, type: res.headers.get('content-type') || '', data, text }
}

const post = (pathname, body) => request(pathname, {
	method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body)
})

test('GET /api/feedback adds the resolved content warnings to cards', async () => {
	const res = await request('/api/feedback?profile=alex&mode=picks')
	assert.equal(res.status, 200)
	assert.match(res.type, /application\/json/)
	assert.equal(res.data.cards[0].id, 'tt1')
	assert.equal(res.data.cards[0].warnings[0].level, 'rape')
	assert.equal(res.data.cards[0].warnings[0].source, 'TMDB keyword: rape')
	assert.equal((await request('/api/feedback?profile=ghost')).status, 400)
})

test('GET /api/formats paginates series lookups and reports progress', async () => {
	const res = await request('/api/formats?profile=alex')
	assert.equal(res.status, 200)
	assert.deepEqual(res.data.cards.map((card) => card.id), ['tts1'])
	assert.deepEqual(res.data.progress, { done: 0, target: 60 })
	assert.equal((await request('/api/formats?profile=ghost')).status, 400)
})

test('GET /api/formats maps a live-engine failure to a JSON error', async () => {
	liveState.failSeries = true
	const res = await request('/api/formats?profile=alex')
	assert.equal(res.status, 500)
	assert.match(res.type, /application\/json/)
	assert.match(res.data.error, /series exploded/)
})

test('POST /api/warnings validates the level, stores a profile label, and clears it', async () => {
	const invalid = await post('/api/warnings', { id: 'tt42', level: 'loud' })
	assert.equal(invalid.status, 400)
	assert.match(invalid.data.error, /level must be one of/)
	const saved = await post('/api/warnings', { id: 'tt42', level: 'implied', profile: 'alex' })
	assert.equal(saved.status, 200)
	assert.equal(saved.data.by, 'alex')
	assert.equal(JSON.parse(fs.readFileSync(path.join(cacheDir, 'warning-overrides.json'), 'utf8')).tt42.level, 'implied')
	const cleared = await post('/api/warnings', { id: 'tt42', level: null, profile: 'alex' })
	assert.equal(cleared.status, 200)
	assert.equal(cleared.data, null)
})

test('POST /api/comparisons accepts a comparison and rejects a missing outcome with JSON', async () => {
	writeJson('ratings.json', { profiles: { alex: { tt3: { rating: 7 }, tt4: { rating: 7 } }, sam: {} } })
	const ok = await post('/api/comparisons', { profile: 'alex', first: 'tt3', second: 'tt4', outcome: 'first' })
	assert.equal(ok.status, 200)
	assert.deepEqual(ok.data.tt3.beats, ['tt4'])
	const bad = await post('/api/comparisons', { profile: 'alex', first: 'tt3', second: 'tt4' })
	assert.equal(bad.status, 400)
	assert.match(bad.data.error, /outcome/)
})

test('GET /api/check flags a title from TMDB keywords and rejects a missing query', async () => {
	const res = await request('/api/check?q=accused')
	assert.equal(res.status, 200)
	assert.equal(res.data.dddEnabled, false)
	assert.equal(res.data.results[0].id, 'tt0094608')
	assert.equal(res.data.results[0].warnings[0].level, 'rape')
	assert.equal(res.data.results[0].keywordsChecked, 2)
	const bad = await request('/api/check?q=')
	assert.equal(bad.status, 400)
	assert.match(bad.type, /application\/json/)
	assert.ok(bad.data.error)
})

test('POST /api/profiles rejects invalid names and creates a valid profile', async () => {
	const bad = await post('/api/profiles', { name: 'household' })
	assert.equal(bad.status, 400)
	assert.match(bad.data.error, /name must be/)
	const ok = await post('/api/profiles', { name: 'Casey' })
	assert.equal(ok.status, 200)
	assert.ok(ok.data.includes('Casey'))
})

test('GET /api/deck maps a fake TMDB pool to cards with warnings', async () => {
	const res = await request('/api/deck?profile=alex&type=movie&count=1')
	assert.equal(res.status, 200)
	assert.equal(res.data[0].id, 'tt0000001')
	assert.equal(res.data[0].warnings[0].level, 'rape')
	assert.equal((await request('/api/deck?profile=ghost')).status, 400)
})

test('GET /api/live/options and POST /api/live go through the live engine', async () => {
	const options = await request('/api/live/options')
	assert.equal(options.status, 200)
	assert.deepEqual(options.data.profiles, ['alex', 'sam'])
	assert.deepEqual(options.data.genres, ['Comedy'])

	const res = await post('/api/live', { members: ['alex'], count: 1 })
	assert.equal(res.status, 200)
	assert.equal(res.data.picks[0].id, 'tt1')
	assert.match(res.data.picks[0].poster, /tt1/)
	assert.equal(res.data.picks[0].warnings[0].level, 'rape')
	assert.equal((await post('/api/live', { members: ['ghost'] })).status, 400)
})

test('POST /api/live passes live-engine errors through with JSON', async () => {
	liveState.failRecommend = true
	const res = await post('/api/live', { members: ['alex'] })
	assert.equal(res.status, 500)
	assert.match(res.type, /application\/json/)
	assert.match(res.data.error, /engine exploded/)
})

test('GET /api/similar validates the query and adds overview, links and warnings', async () => {
	assert.equal((await request('/api/similar')).status, 400)
	assert.equal((await request('/api/similar?id=tt1&members=ghost')).status, 400)
	const res = await request('/api/similar?id=tt1&members=alex&count=2')
	assert.equal(res.status, 200)
	assert.equal(res.data.title.overview, 'about tt1')
	assert.equal(res.data.similar[0].poster, 'https://images.metahub.space/poster/medium/tt2/img')
	assert.equal(res.data.similar[0].warnings[0].source, 'TMDB keyword: sexual abuse')
})

test('GET /api/refresh-status returns JSON status', async () => {
	const res = await request('/api/refresh-status')
	assert.equal(res.status, 200)
	assert.equal(typeof res.data.running, 'boolean')
	assert.ok(Array.isArray(res.data.errors))
})

test('invalid poster route parameters return 404', async () => {
	assert.equal((await request('/poster/gore/tt1.jpg')).status, 404)
	assert.equal((await request('/poster/rape/not-an-id.jpg')).status, 404)
})

test('invalid JSON bodies return a JSON 400 error', async () => {
	const res = await request('/api/ratings', {
		method: 'POST', headers: { 'content-type': 'application/json' }, body: '{'
	})
	assert.equal(res.status, 400)
	assert.match(res.type, /application\/json/)
	assert.equal(res.data.error, 'invalid JSON body')
})
