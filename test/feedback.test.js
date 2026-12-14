const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const { feedbackQueue, TEST_SET_SIZE, EXPLORE_EVERY } = require('../lib/feedback')
const { PICKS_FILE } = require('../lib/engine')

const item = (prefix, ii, kind) => ({ id: `${prefix}${ii}`, name: `${prefix} ${ii}`, year: 2000 + ii, ...(kind ? { kind } : {}) })
const range = (count) => Array.from({ length: count }, (_, ii) => ii)

function writePicks() {
	const picks = {
		profiles: {
			alex: {
				movie: range(10).map((ii) => item('ttm', ii)),
				series: range(10).map((ii) => item('tts', ii)),
				explore: range(TEST_SET_SIZE + 10).map((ii) => item('tte', ii, ii % 2 ? 'series' : 'movie'))
			}
		}
	}
	fs.writeFileSync(path.join(cacheDir, PICKS_FILE), JSON.stringify(picks))
}

function fakeTmdb() {
	const calls = []
	return {
		calls,
		findByImdbId: async (id) => {
			calls.push(id)
			return { movie_results: [{ id: 1, overview: `about ${id}` }], tv_results: [{ id: 2, overview: `show ${id}` }] }
		},
		videos: async () => ({ results: [] })
	}
}

const ids = (result) => result.cards.map((card) => card.id)

beforeEach(() => {
	for (const file of fs.readdirSync(cacheDir)) fs.rmSync(path.join(cacheDir, file), { force: true })
	writePicks()
})

test('the test set is fixed from the first exploration titles, with progress', async () => {
	const first = await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'test', count: 5, tmdbClient: fakeTmdb() })
	assert.deepEqual(ids(first), ['tte0', 'tte1', 'tte2', 'tte3', 'tte4'])
	assert.deepEqual(first.progress, { done: 0, total: TEST_SET_SIZE })
	assert.equal(first.cards[1].type, 'series')
	assert.ok(first.cards.every((card) => card.testSet === true))

	// A new exploration sample later does not change the stored test set.
	fs.writeFileSync(path.join(cacheDir, PICKS_FILE), JSON.stringify({ profiles: { alex: { movie: [], series: [], explore: [] } } }))
	const judgements = { tte0: { verdict: 'want', holdout: true }, tte1: { unseen: true } }
	const later = await feedbackQueue({ profile: 'alex', judgements, mode: 'test', count: 3, tmdbClient: fakeTmdb() })
	assert.deepEqual(ids(later), ['tte1', 'tte2', 'tte3'])
	assert.deepEqual(later.progress, { done: 1, total: TEST_SET_SIZE })
})

test('picks mix engine titles with one exploration title in every few', async () => {
	await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'test', count: 1, tmdbClient: fakeTmdb() })
	const result = await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'picks', count: 8, tmdbClient: fakeTmdb() })

	assert.deepEqual(ids(result), ['ttm0', 'tts0', 'ttm1', `tte${TEST_SET_SIZE}`, 'tts1', 'ttm2', 'tts2', `tte${TEST_SET_SIZE + 1}`])
	assert.equal(result.cards.filter((card) => card.id.startsWith('tte')).length, 8 / EXPLORE_EVERY)
	assert.ok(result.cards.every((card) => card.source === (card.id.startsWith('tte') ? 'explore' : 'engine')))
	assert.ok(result.cards.every((card) => !card.testSet))
	assert.equal(result.progress, null)
})

test('picks skip answered titles, but keep titles only marked "haven\'t seen"', async () => {
	const judgements = { ttm0: { verdict: 'loved' }, tts0: { notInterested: true }, ttm1: { unseen: true }, tts1: { rating: 7 } }
	const result = await feedbackQueue({ profile: 'alex', judgements, mode: 'picks', count: 4, tmdbClient: fakeTmdb() })
	assert.deepEqual(ids(result), ['ttm1', 'ttm2', 'tts2', `tte${TEST_SET_SIZE}`])
})

test('picks never show titles reserved for the test set, even before it exists', async () => {
	const result = await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'picks', count: 20, tmdbClient: fakeTmdb() })
	const explored = ids(result).filter((id) => id.startsWith('tte')).map((id) => Number(id.slice(3)))
	assert.ok(explored.length > 0)
	assert.ok(explored.every((position) => position >= TEST_SET_SIZE))
})

test('a profile without picks gets an empty queue', async () => {
	const result = await feedbackQueue({ profile: 'nobody', judgements: {}, mode: 'test', count: 5, tmdbClient: fakeTmdb() })
	assert.deepEqual(result, { cards: [], progress: null })
})

test('feedback cards carry TMDB keyword matches, including stored test-set cards', async () => {
	const picks = {
		profiles: {
			alex: {
				movie: [{ ...item('ttm', 0), keywords: ['rape'] }],
				series: [],
				explore: range(TEST_SET_SIZE).map((ii) => ({ ...item('tte', ii, 'movie'), ...(ii === 0 ? { keywords: ['sexual abuse'] } : {}) }))
			}
		},
		keywords: { ttm0: ['rape'], tte0: ['sexual abuse'], tte1: ['rape'] }
	}
	fs.writeFileSync(path.join(cacheDir, PICKS_FILE), JSON.stringify(picks))
	const saved = await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'test', count: 2, tmdbClient: fakeTmdb() })
	assert.deepEqual(saved.cards.map((card) => card.keywords), [['sexual abuse'], ['rape']])

	const picksResult = await feedbackQueue({ profile: 'alex', judgements: {}, mode: 'picks', count: 1, tmdbClient: fakeTmdb() })
	assert.deepEqual(picksResult.cards[0].keywords, ['rape'])
})
