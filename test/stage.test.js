const { test } = require('node:test')
const assert = require('node:assert/strict')
const { RATING_WORDS, RATING_BUCKETS } = require('../public/stage')

test('the rating buckets cover every score once, in order', () => {
	const scores = RATING_BUCKETS.flatMap((bucket) =>
		Array.from({ length: bucket.to - bucket.from + 1 }, (_, offset) => bucket.from + offset))
	assert.deepEqual(scores, RATING_WORDS.map((_, index) => index + 1))
})

test('every bucket offers a choice of score', () => {
	for (const bucket of RATING_BUCKETS) assert.ok(bucket.to > bucket.from, bucket.label)
})
