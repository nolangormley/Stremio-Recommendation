const { test } = require('node:test')
const assert = require('node:assert/strict')
const { pendingHistory } = require('../lib/history')

const watched = (id, lastWatched) => ({
	_id: id,
	name: id,
	type: 'movie',
	removed: true,
	temp: true,
	state: { lastWatched, timesWatched: 1 }
})
const LIBRARY = [
	watched('tt1', '2026-09-01T00:00:00Z'),
	watched('tt2', '2026-09-03T00:00:00Z'),
	watched('tt3', '2026-09-02T00:00:00Z'),
	watched('tt4', '2026-09-04T00:00:00Z')
]

test('hides titles the profile rated or dismissed, newest first', () => {
	const judgements = { tt1: { rating: 8 }, tt2: { dismissed: true }, tt3: { notInterested: true } }
	assert.deepEqual(pendingHistory(LIBRARY, judgements, 0).map((item) => item.id), ['tt4', 'tt3'])
})

test("another profile's judgements do not hide anything", () => {
	const alex = { tt1: { rating: 8 }, tt2: { dismissed: true } }
	const sam = {}
	assert.equal(pendingHistory(LIBRARY, alex, 0).length, 2)
	assert.deepEqual(pendingHistory(LIBRARY, sam, 0).map((item) => item.id), ['tt4', 'tt2', 'tt3', 'tt1'])
})

test('keeps only titles watched since the cutoff', () => {
	const since = new Date('2026-09-02T12:00:00Z').getTime()
	assert.deepEqual(pendingHistory(LIBRARY, {}, since).map((item) => item.id), ['tt4', 'tt2'])
})
