const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const formatLabels = require('../lib/formatLabels')

const SERIES = new Set(['tts1', 'tts2', 'tts3', 'tts4'])
const seriesInfo = async (ids) => ids.filter((id) => SERIES.has(id)).map((id) => ({ id, name: `Show ${id}`, year: 2020 }))

const played = (id, type, lastWatched) => ({ _id: id, type, name: id, state: { lastWatched, timesWatched: 1 } })

beforeEach(() => {
	for (const file of fs.readdirSync(cacheDir)) fs.rmSync(path.join(cacheDir, file))
	fs.writeFileSync(path.join(cacheDir, 'ratings.json'), JSON.stringify({ profiles: {
		alex: { tts3: { rating: 8 }, ttm1: { rating: 6 }, tts4: { verdict: 'want' } },
		sam: { tts2: { verdict: 'loved' } }
	} }))
})

test('parseLabel accepts the three answers and null', () => {
	for (const format of formatLabels.FORMATS) assert.deepEqual(formatLabels.parseLabel({ format }), { format })
	assert.deepEqual(formatLabels.parseLabel({ format: null }), { format: null })
	assert.match(formatLabels.parseLabel({ format: 'anthology' }).error, /format must be one of/)
	assert.match(formatLabels.parseLabel({}).error, /format must be one of/)
})

test('the queue has watched series newest first, then series that someone has seen', async () => {
	const libraryItems = [
		played('tts1', 'series', '2026-01-01'),
		played('tts2', 'series', '2026-03-01'),
		played('ttm2', 'movie', '2026-04-01')
	]
	const { cards, progress } = await formatLabels.labelQueue({ libraryItems, seriesInfo, count: 10 })
	assert.deepEqual(cards.map((card) => card.id), ['tts2', 'tts1', 'tts3'])
	assert.equal(cards[0].type, 'series')
	assert.match(cards[0].poster, /tts2/)
	assert.deepEqual(progress, { done: 0, target: formatLabels.LABEL_TARGET })
})

test('labelled shows leave the queue, and "unsure" does not count toward the target', async () => {
	formatLabels.saveLabel('tts2', 'drop_in', 'sam')
	formatLabels.saveLabel('tts3', 'unsure', 'alex')
	const { cards, progress } = await formatLabels.labelQueue({ libraryItems: [], seriesInfo, count: 10 })
	assert.deepEqual(cards, [])
	assert.equal(progress.done, 1)

	const stored = JSON.parse(fs.readFileSync(path.join(cacheDir, formatLabels.FILE)))
	assert.equal(stored.tts2.format, 'drop_in')
	assert.equal(stored.tts2.by, 'sam')
})

test('a null label clears it', async () => {
	formatLabels.saveLabel('tts2', 'in_order', 'sam')
	assert.equal(formatLabels.saveLabel('tts2', null, 'sam'), null)
	const { cards } = await formatLabels.labelQueue({ libraryItems: [], seriesInfo, count: 10 })
	assert.deepEqual(cards.map((card) => card.id), ['tts3', 'tts2'])
})

test('labelQueue bounds the ids sent per series lookup', async () => {
	const libraryItems = Array.from({ length: 30 }, (_, ii) => played(`tts${ii}`, 'series', `2026-01-${String(ii + 1).padStart(2, '0')}`))
	const calls = []
	const batched = async (ids) => {
		calls.push(ids)
		return ids.map((id) => ({ id, name: `Show ${id}`, year: 2020 }))
	}
	const { cards } = await formatLabels.labelQueue({ libraryItems, seriesInfo: batched, count: 5, batchSize: 10 })
	assert.equal(calls.length, 1)
	assert.equal(calls[0].length, 10)
	assert.equal(cards.length, 5)
})

test('the engine is not asked when nothing is left to label', async () => {
	fs.writeFileSync(path.join(cacheDir, 'ratings.json'), JSON.stringify({ profiles: { alex: {} } }))
	const failing = async () => { throw new Error('should not be called') }
	assert.deepEqual((await formatLabels.labelQueue({ libraryItems: [], seriesInfo: failing, count: 10 })).cards, [])
})
