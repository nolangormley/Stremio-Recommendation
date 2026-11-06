const { test, before, after } = require('node:test')
const assert = require('node:assert/strict')
const http = require('http')
const { useTempCache } = require('./tempCache')

useTempCache()

const TITLE = { id: 'tt1', kind: 'movie', name: 'Heat', year: 1995, warnings: [] }
const LIKE = [
	{ id: 'tt2', kind: 'movie', name: 'Collateral', year: 2004, link: 'director Michael Mann', warnings: [] },
	{ id: 'tt3', kind: 'movie', name: 'Ronin', year: null, link: null, warnings: [{ topic: 'sexual assault', source: 'TMDB keyword: rape' }] }
]
const requests = []
let server

before(async () => {
	server = http.createServer((req, res) => {
		let body = ''
		req.on('data', (chunk) => { body += chunk })
		req.on('end', () => {
			const parsed = JSON.parse(body)
			requests.push({ path: req.url, body: parsed })
			const known = parsed.id === 'tt1' || parsed.query === 'heat'
			res.writeHead(200, { 'content-type': 'application/json' })
			res.end(JSON.stringify(known ? { title: TITLE, similar: LIKE } : { title: null, similar: [] }))
		})
	})
	await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
	process.env.LIVE_ENGINE_PORT = String(server.address().port)
})
after(() => server.close())

const fakeTmdb = {
	findByImdbId: async (id) => ({ movie_results: [{ id: 7, overview: `about ${id}` }] }),
	videos: async () => ({ results: [] })
}

test('parseSimilarQuery checks the id and the profiles and clamps the count', () => {
	const { parseSimilarQuery } = require('../lib/similar')
	const profiles = ['alex', 'sam']
	assert.deepEqual(parseSimilarQuery({ id: 'tt1', members: 'alex,sam', count: '5' }, profiles), { id: 'tt1', members: ['alex', 'sam'], count: 5 })
	assert.deepEqual(parseSimilarQuery({ id: 'tt1' }, profiles), { id: 'tt1', members: [], count: 12 })
	assert.equal(parseSimilarQuery({ id: 'tt1', count: '500' }, profiles).count, 20)
	assert.deepEqual(parseSimilarQuery({}, profiles), { error: 'missing id' })
	assert.deepEqual(parseSimilarQuery({ id: ['tt1'] }, profiles), { error: 'missing id' })
	assert.deepEqual(parseSimilarQuery({ id: 'tt1', members: 'alex,ghost' }, profiles), { error: 'unknown profile: ghost' })
})

test('similarTitles adds the overview to the title and posters to every card', async () => {
	const { similarTitles } = require('../lib/similar')
	const { title, similar } = await similarTitles({ id: 'tt1', members: ['alex'], count: 2, tmdbClient: fakeTmdb })
	assert.deepEqual(requests.at(-1), { path: '/similar', body: { id: 'tt1', members: ['alex'], count: 2 } })
	assert.equal(title.overview, 'about tt1')
	assert.equal(title.links.imdb, 'https://www.imdb.com/title/tt1/')
	assert.equal(title.poster, 'https://images.metahub.space/poster/medium/tt1/img')
	assert.deepEqual(similar.map((card) => [card.id, card.type, card.poster]), [
		['tt2', 'movie', 'https://images.metahub.space/poster/medium/tt2/img'],
		['tt3', 'movie', 'https://images.metahub.space/poster/medium/tt3/img']
	])
	assert.deepEqual(await similarTitles({ id: 'tt9', members: [], count: 2, tmdbClient: fakeTmdb }), { title: null, similar: [] })
})

test('searchMetas serves the search catalogs from the best name match', async () => {
	const { searchMetas, SEARCH_CATALOGS } = require('../lib/similar')
	assert.ok(SEARCH_CATALOGS.every((catalog) => catalog.extra[0].name === 'search' && catalog.extra[0].isRequired))
	const metas = await searchMetas('similar-movie', { search: ' heat ' })
	assert.deepEqual(requests.at(-1), { path: '/similar', body: { query: 'heat', kind: 'movie', count: 20 } })
	assert.deepEqual(metas[0], {
		id: 'tt2',
		type: 'movie',
		name: 'Collateral',
		poster: 'https://images.metahub.space/poster/medium/tt2/img',
		releaseInfo: '2004',
		description: 'Like Heat (1995): director Michael Mann.'
	})
	assert.equal(metas[1].description, 'Warning: sexual assault (TMDB keyword: rape). Like Heat (1995).')
	assert.equal(metas[1].releaseInfo, undefined)
	assert.deepEqual(await searchMetas('similar-series', { search: 'nothing like it' }), [])
	assert.deepEqual(await searchMetas('similar-series', {}), [])
	assert.equal(await searchMetas('graph-movie-household', { search: 'heat' }), null)
})
