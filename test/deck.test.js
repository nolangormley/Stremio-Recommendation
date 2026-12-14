const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const ratings = require('../lib/ratings')
const deck = require('../lib/deck')

// Serves `perPage` titles per discover page; ids encode type and position.
function fakeTmdb({ perPage = 3, missingImdb = new Set() } = {}) {
	const calls = { discover: [], externalIds: 0 }
	return {
		calls,
		discover: async (tmdbType, { page }) => {
			calls.discover.push(`${tmdbType}:${page}`)
			const results = Array.from({ length: perPage }, (_, ii) => {
				const id = (page - 1) * perPage + ii
				return tmdbType === 'movie'
					? { id, title: `Movie ${id}`, release_date: '2001-01-01', poster_path: '/m.jpg' }
					: { id, name: `Show ${id}`, first_air_date: '2010-05-05' }
			})
			return { results }
		},
		externalIds: async (tmdbType, id) => {
			calls.externalIds += 1
			const imdbId = `tt-${tmdbType}-${id}`
			return { imdb_id: missingImdb.has(imdbId) ? null : imdbId }
		}
	}
}

beforeEach(() => {
	for (const file of ['ratings.json', 'deck-pool.json']) fs.rmSync(path.join(cacheDir, file), { force: true })
	ratings.createProfile('alex')
})

test('nextCards fetches pages until it has enough cards and maps TMDB fields', async () => {
	const tmdbClient = fakeTmdb()
	const cards = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 5 })

	assert.equal(cards.length, 5)
	assert.deepEqual(tmdbClient.calls.discover, ['movie:1', 'movie:2'])
	assert.deepEqual(cards[0], {
		id: 'tt-movie-0',
		type: 'movie',
		name: 'Movie 0',
		year: '2001',
		poster: 'https://image.tmdb.org/t/p/w500/m.jpg',
		overview: ''
	})
})

test('nextCards reuses the cached pool and leaves out judged titles', async () => {
	await deck.nextCards({ tmdbClient: fakeTmdb(), profile: 'alex', types: ['movie'], count: 3 })
	ratings.judge('alex', 'tt-movie-0', { rating: 8 })
	ratings.judge('alex', 'tt-movie-1', { notInterested: true })

	const tmdbClient = fakeTmdb()
	const cards = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 })

	assert.deepEqual(cards.map((card) => card.id), ['tt-movie-2', 'tt-movie-3', 'tt-movie-4'])
	assert.deepEqual(tmdbClient.calls.discover, ['movie:2'])
})

test('nextCards drops titles without an IMDb id', async () => {
	const tmdbClient = fakeTmdb({ missingImdb: new Set(['tt-movie-1']) })
	const cards = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 })

	assert.deepEqual(cards.map((card) => card.id), ['tt-movie-0', 'tt-movie-2', 'tt-movie-3'])
})

test('nextCards stops at the page limit when every title is judged', async () => {
	const tmdbClient = fakeTmdb({ perPage: 1 })
	for (let ii = 0; ii < 60; ii++) ratings.judge('alex', `tt-tv-${ii}`, { rating: 5 })

	const cards = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['series'], count: 1 })

	assert.deepEqual(cards, [])
	assert.equal(tmdbClient.calls.discover.length, 50)
})

test('concurrent nextCards calls do not fetch the same page twice', async () => {
	const tmdbClient = fakeTmdb()
	await Promise.all([
		deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 }),
		deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 })
	])
	assert.deepEqual(tmdbClient.calls.discover, ['movie:1'])
})

test('pickCards alternates types and skips judged titles', () => {
	const card = (id) => ({ id })
	const pool = {
		movie: { items: [card('m1'), card('m2'), card('m3')] },
		series: { items: [card('s1')] }
	}
	const cards = deck.pickCards(pool, new Set(['m2']), ['movie', 'series'], 10)

	assert.deepEqual(cards.map((entry) => entry.id), ['m1', 's1', 'm3'])
})

test('nextCards serves watched titles first, then the pool', async () => {
	const watched = [
		{ id: 'tt-w1', type: 'series', name: 'Watched show', lastWatched: '2026-10-28T00:00:00Z' },
		{ id: 'tt-w2', type: 'movie', name: 'Watched film', lastWatched: '2026-10-27T00:00:00Z' }
	]
	const cards = await deck.nextCards({ tmdbClient: fakeTmdb(), profile: 'alex', types: ['movie', 'series'], count: 4, watched })

	assert.deepEqual(cards.map((card) => card.id), ['tt-w1', 'tt-w2', 'tt-movie-0', 'tt-tv-0'])
	assert.deepEqual(cards[0], {
		id: 'tt-w1',
		type: 'series',
		name: 'Watched show',
		year: null,
		poster: 'https://images.metahub.space/poster/medium/tt-w1/img',
		overview: '',
		watched: true,
		lastWatched: '2026-10-28T00:00:00Z'
	})
})

test('nextCards leaves out watched titles of other types or already judged', async () => {
	ratings.judge('alex', 'tt-w1', { unseen: true })
	const watched = [
		{ id: 'tt-w1', type: 'movie', name: 'Judged', lastWatched: '2026-10-28T00:00:00Z' },
		{ id: 'tt-w2', type: 'series', name: 'Other type', lastWatched: '2026-10-28T00:00:00Z' },
		{ id: 'tt-w3', type: 'movie', name: 'Kept', lastWatched: '2026-10-28T00:00:00Z' }
	]
	const cards = await deck.nextCards({ tmdbClient: fakeTmdb(), profile: 'alex', types: ['movie'], count: 2, watched })

	assert.deepEqual(cards.map((card) => card.id), ['tt-w3', 'tt-movie-0'])
})

test('nextCards does not fetch the pool when watched titles fill the batch', async () => {
	const tmdbClient = fakeTmdb()
	const watched = [{ id: 'tt-movie-0', type: 'movie', name: 'Movie 0', lastWatched: '2026-10-28T00:00:00Z' }]
	const cards = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 1, watched })

	assert.deepEqual(cards.map((card) => card.id), ['tt-movie-0'])
	assert.equal(cards[0].watched, true)
	assert.deepEqual(tmdbClient.calls.discover, [])
})

test('pickCards serves titles seen by another profile first, in pool order', () => {
	const card = (id) => ({ id })
	const pool = { movie: { items: [card('m1'), card('m2'), card('m3'), card('m4')] } }
	const seenBy = new Map([['m3', 'sam'], ['m4', 'sam']])
	const cards = deck.pickCards(pool, new Set(), ['movie'], 10, seenBy)

	assert.deepEqual(cards.map((entry) => entry.id), ['m3', 'm4', 'm1', 'm2'])
	assert.equal(cards[0].seenBy, 'sam')
	assert.equal(cards[2].seenBy, undefined)
})

test('nextCards puts pool titles that another profile rated first', async () => {
	await deck.nextCards({ tmdbClient: fakeTmdb(), profile: 'alex', types: ['movie'], count: 6 })
	ratings.createProfile('sam')
	ratings.judge('sam', 'tt-movie-4', { rating: 7 })
	ratings.judge('sam', 'tt-movie-2', { verdict: 'loved' })
	ratings.judge('sam', 'tt-movie-1', { unseen: true })
	ratings.judge('sam', 'tt-movie-3', { verdict: 'want' })

	const cards = await deck.nextCards({ tmdbClient: fakeTmdb(), profile: 'alex', types: ['movie'], count: 4 })

	assert.deepEqual(cards.map((card) => card.id), ['tt-movie-2', 'tt-movie-4', 'tt-movie-0', 'tt-movie-1'])
	assert.equal(cards[0].seenBy, 'sam')
})

test('ratingAnchors lists rated pool titles per type and score, most-voted first', () => {
	const item = (id, name) => ({ id, type: 'movie', name, year: '2001' })
	fs.writeFileSync(path.join(cacheDir, 'deck-pool.json'), JSON.stringify({
		movie: { pagesFetched: 1, items: [item('tt1', 'One'), item('tt2', 'Two'), item('tt3', 'Three'), item('tt4', 'Four'), item('tt5', 'Five')] },
		series: { pagesFetched: 1, items: [{ id: 'tt9', type: 'series', name: 'Show', year: '2010' }] }
	}))
	for (const id of ['tt1', 'tt2', 'tt4']) ratings.judge('alex', id, { rating: 7 })
	ratings.judge('alex', 'tt3', { rating: 3 })
	ratings.judge('alex', 'tt5', { notInterested: true })
	ratings.judge('alex', 'tt9', { rating: 7 })

	const anchors = deck.ratingAnchors('alex', 2)
	assert.deepEqual(anchors.movie[7].map((anchor) => anchor.name), ['One', 'Two'])
	assert.deepEqual(anchors.movie[3], [{ id: 'tt3', name: 'Three', year: '2001' }])
	assert.deepEqual(Object.keys(anchors.movie), ['3', '7'])
	assert.deepEqual(anchors.series[7].map((anchor) => anchor.id), ['tt9'])
})

test('rerateCard picks the oldest mid rating of a pool title that was never rated again', () => {
	const now = Date.parse('2026-11-06T00:00:00Z')
	const daysAgo = (days) => new Date(now - days * 24 * 60 * 60 * 1000).toISOString()
	const item = (id) => ({ id, type: 'movie', name: id, year: '2001' })
	const pool = { movie: { items: ['old', 'older', 'recent', 'extreme', 'again', 'held', 'low'].map(item) }, series: { items: [] } }
	const judgements = {
		old: { rating: 7, ratedAt: daysAgo(30) },
		older: { rating: 6, ratedAt: daysAgo(60) },
		recent: { rating: 7, ratedAt: daysAgo(3) },
		extreme: { rating: 10, ratedAt: daysAgo(90) },
		again: { rating: 7, ratedAt: daysAgo(90), rerates: [{ rating: 6, ratedAt: daysAgo(1) }] },
		held: { rating: 7, ratedAt: daysAgo(90), holdout: true },
		low: { rating: 2, ratedAt: daysAgo(90) },
		offPool: { rating: 7, ratedAt: daysAgo(120) }
	}
	assert.deepEqual(deck.rerateCard(pool, ['movie'], judgements, now), { ...item('older'), rerate: true })
	delete judgements.older
	assert.equal(deck.rerateCard(pool, ['movie'], judgements, now).id, 'old')
	assert.equal(deck.rerateCard(pool, ['series'], judgements, now), null)
})

test('ratingAnchors and pairCard use the mean of re-rated titles', () => {
	const item = (id) => ({ id, type: 'movie', name: id, year: '2001' })
	fs.writeFileSync(path.join(cacheDir, 'deck-pool.json'), JSON.stringify({
		movie: { pagesFetched: 1, items: [item('tt1'), item('tt2')] },
		series: { pagesFetched: 0, items: [] }
	}))
	ratings.judge('alex', 'tt1', { rating: 6 })
	ratings.rerate('alex', 'tt1', 8)
	ratings.judge('alex', 'tt2', { rating: 7 })
	assert.deepEqual(deck.ratingAnchors('alex', 2).movie[7].map((anchor) => anchor.id), ['tt1', 'tt2'])
	assert.equal(deck.pairCard({ movie: { items: [item('tt1'), item('tt2')] }, series: { items: [] } }, ['movie'], ratings.forProfile('alex')).id, 'pair:tt1:tt2')
})

test('nextCards stops when discover returns an empty page', async () => {
	const calls = []
	const tmdbClient = {
		discover: async (tmdbType, { page }) => {
			calls.push(`${tmdbType}:${page}`)
			return { results: [], total_pages: 0 }
		},
		externalIds: async () => ({ imdb_id: 'tt-none' })
	}
	assert.deepEqual(await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 }), [])
	await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 3 })
	assert.deepEqual(calls, ['movie:1'])
})

test('nextCards retries a page when an external id lookup failed', async () => {
	let failFirst = true
	const calls = []
	const tmdbClient = {
		discover: async (tmdbType, { page }) => {
			calls.push(`${tmdbType}:${page}`)
			return { results: [{ id: 0, title: 'Zero' }, { id: 1, title: 'One' }] }
		},
		externalIds: async (tmdbType, id) => {
			if (id === 0 && failFirst) {
				failFirst = false
				throw new Error('TMDB 503')
			}
			return { imdb_id: `tt-${id}` }
		}
	}
	const first = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 2 })
	assert.deepEqual(first.map((card) => card.id), ['tt-1'])
	const second = await deck.nextCards({ tmdbClient, profile: 'alex', types: ['movie'], count: 2 })
	assert.deepEqual(second.map((card) => card.id), ['tt-1', 'tt-0'])
	assert.deepEqual(calls, ['movie:1', 'movie:1'])
})

test('pairCard pairs same-rated titles of one type that were never compared', () => {
	const item = (id, type = 'movie') => ({ id, type, name: id, year: '2001' })
	const pool = {
		movie: { items: ['a', 'b', 'c', 'd', 'e'].map((id) => item(id)) },
		series: { items: [item('s1', 'series'), item('s2', 'series')] }
	}
	const judgements = {
		a: { rating: 7 }, b: { rating: 7 }, c: { rating: 7 }, d: { rating: 6 }, e: { rating: 6, holdout: true },
		s1: { rating: 7 }, s2: { rating: 8 }
	}
	const first = deck.pairCard(pool, ['movie', 'series'], judgements)
	assert.equal(first.id, 'pair:a:b')
	assert.deepEqual(first.pair.map((card) => card.id), ['a', 'b'])

	judgements.a.beats = ['b']
	assert.equal(deck.pairCard(pool, ['movie'], judgements).id, 'pair:c:a')
	judgements.c.ties = ['a', 'b']
	assert.equal(deck.pairCard(pool, ['movie'], judgements), null)
	assert.equal(deck.pairCard(pool, ['series'], judgements), null)
})
