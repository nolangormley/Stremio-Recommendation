const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const { withDetails, pickTrailer } = require('../lib/details')

const video = (key, type, official, language = 'en', site = 'YouTube') => ({ key, type, official, iso_639_1: language, site })

function fakeTmdb({ match = true, videos = [] } = {}) {
	const calls = []
	return {
		calls,
		findByImdbId: async (id) => {
			calls.push(`find:${id}`)
			return match
				? { movie_results: [{ id: 11, overview: `about ${id}` }], tv_results: [{ id: 22, overview: `show ${id}` }] }
				: { movie_results: [], tv_results: [] }
		},
		videos: async (tmdbType, tmdbId) => {
			calls.push(`videos:${tmdbType}/${tmdbId}`)
			return { results: videos }
		}
	}
}

beforeEach(() => fs.rmSync(path.join(cacheDir, 'card-details.json'), { force: true }))

test('pickTrailer prefers official English YouTube trailers, then trailers, then teasers', () => {
	assert.equal(pickTrailer([
		video('teaser', 'Teaser', true),
		video('fan', 'Trailer', false),
		video('vimeo', 'Trailer', true, 'en', 'Vimeo'),
		video('dub', 'Trailer', true, 'de'),
		video('best', 'Trailer', true),
		video('clip', 'Clip', true)
	]), 'best')
	assert.equal(pickTrailer([video('teaser', 'Teaser', true), video('fan', 'Trailer', false)]), 'fan')
	assert.equal(pickTrailer([video('teaser', 'Teaser', false)]), 'teaser')
	assert.equal(pickTrailer([video('clip', 'Featurette', true)]), null)
})

test('withDetails adds the overview, trailer, and links, and caches them', async () => {
	const tmdbClient = fakeTmdb({ videos: [video('abc123', 'Trailer', true)] })
	const cards = [{ id: 'tt1', type: 'movie', name: 'The Thing' }, { id: 'tt2', type: 'series', name: 'A Show' }]
	const [movie, show] = await withDetails(cards, tmdbClient)

	assert.equal(movie.overview, 'about tt1')
	assert.equal(movie.trailer, 'abc123')
	assert.deepEqual(movie.links, {
		imdb: 'https://www.imdb.com/title/tt1/',
		rottenTomatoes: 'https://www.rottentomatoes.com/search?search=The%20Thing'
	})
	assert.equal(show.overview, 'show tt2')
	assert.ok(tmdbClient.calls.includes('videos:tv/22'))

	await withDetails(cards, tmdbClient)
	assert.equal(tmdbClient.calls.length, 4)
})

test('withDetails refetches entries cached before trailers existed', async () => {
	fs.writeFileSync(path.join(cacheDir, 'card-details.json'), JSON.stringify({ tt1: { overview: 'old' } }))
	const [card] = await withDetails([{ id: 'tt1', type: 'movie', name: 'X' }], fakeTmdb({ videos: [video('new', 'Trailer', true)] }))
	assert.equal(card.trailer, 'new')
})

test('concurrent withDetails calls keep both cache entries', async () => {
	const gates = []
	const client = {
		findByImdbId: (id) => new Promise((resolve) => gates.push(() => resolve({ movie_results: [{ id: 1, overview: `about ${id}` }], tv_results: [] }))),
		videos: async () => ({ results: [] })
	}
	const first = withDetails([{ id: 'tt1', type: 'movie', name: 'One' }], client)
	const second = withDetails([{ id: 'tt2', type: 'movie', name: 'Two' }], client)
	const waitFor = async (count) => {
		for (let attempt = 0; attempt < 50 && gates.length < count; attempt++) await new Promise((resolve) => setTimeout(resolve, 1))
	}
	await waitFor(1)
	assert.equal(gates.length, 1)
	gates[0]()
	await waitFor(2)
	gates[1]()
	const [[one], [two]] = await Promise.all([first, second])
	assert.equal(one.overview, 'about tt1')
	assert.equal(two.overview, 'about tt2')
	assert.deepEqual(Object.keys(JSON.parse(fs.readFileSync(path.join(cacheDir, 'card-details.json'), 'utf8'))).sort(), ['tt1', 'tt2'])
})

test('a title unknown to TMDB, or a TMDB failure, still yields a card', async () => {
	const [unknown] = await withDetails([{ id: 'tt9', type: 'movie', name: 'Y' }], fakeTmdb({ match: false }))
	assert.equal(unknown.overview, '')
	assert.equal(unknown.trailer, null)

	const failing = { findByImdbId: async () => { throw new Error('TMDB 503') } }
	const [card] = await withDetails([{ id: 'tt8', type: 'movie', name: 'Z' }], failing)
	assert.equal(card.trailer, null)
	assert.ok(card.links.imdb)
})
