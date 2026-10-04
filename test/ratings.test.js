const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const ratings = require('../lib/ratings')

beforeEach(() => fs.rmSync(path.join(cacheDir, 'ratings.json'), { force: true }))

test('createProfile adds a profile once and trims the name', () => {
	ratings.createProfile('  alex ')
	assert.deepEqual(ratings.createProfile('alex'), ['alex'])
})

test('isValidProfileName rejects empty, long, and odd names', () => {
	assert.equal(ratings.isValidProfileName('sam'), true)
	assert.equal(ratings.isValidProfileName('   '), false)
	assert.equal(ratings.isValidProfileName('x'.repeat(25)), false)
	assert.equal(ratings.isValidProfileName('<script>'), false)
	assert.equal(ratings.isValidProfileName(undefined), false)
})

test('judge keeps each profile separate', () => {
	ratings.createProfile('alex')
	ratings.createProfile('sam')
	ratings.judge('alex', 'tt1', { rating: 9 })
	ratings.judge('sam', 'tt1', { rating: 2 })

	assert.equal(ratings.forProfile('alex').tt1.rating, 9)
	assert.equal(ratings.forProfile('sam').tt1.rating, 2)
})

test('judge records unseen and clears with null', () => {
	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', { unseen: true })
	assert.equal(ratings.forProfile('alex').tt1.unseen, true)

	assert.equal(ratings.judge('alex', 'tt1', null), null)
	assert.deepEqual(ratings.forProfile('alex'), {})
})

test('judge rejects an unknown profile', () => {
	assert.throws(() => ratings.judge('ghost', 'tt1', { rating: 5 }), /unknown profile/)
})

test('householdRatings averages rated titles and ignores unseen', () => {
	ratings.createProfile('alex')
	ratings.createProfile('sam')
	ratings.judge('alex', 'tt1', { rating: 9 })
	ratings.judge('sam', 'tt1', { rating: 4 })
	ratings.judge('sam', 'tt2', { unseen: true })
	ratings.judge('alex', 'tt3', { rating: 7 })

	assert.deepEqual(ratings.householdRatings(), { tt1: { rating: 6.5 }, tt3: { rating: 7 } })
})

test('weightForRating maps the scale onto recommendation weights', () => {
	assert.equal(ratings.weightForRating(null), 1)
	assert.equal(ratings.weightForRating(3), 0)
	assert.equal(ratings.weightForRating(5), 0.5)
	assert.equal(ratings.weightForRating(6.5), 1)
	assert.equal(ratings.weightForRating(9), 1.75)
	assert.equal(ratings.weightForRating(10), 2.5)
})

test('parseJudgement accepts each kind of judgement', () => {
	assert.deepEqual(ratings.parseJudgement({ rating: 7 }), { judgement: { rating: 7 } })
	assert.deepEqual(ratings.parseJudgement({ unseen: true }), { judgement: { unseen: true } })
	assert.deepEqual(ratings.parseJudgement({ notInterested: true }), { judgement: { notInterested: true } })
	assert.deepEqual(ratings.parseJudgement({ dismissed: true }), { judgement: { dismissed: true } })
	assert.deepEqual(ratings.parseJudgement({ rating: null }), { judgement: null })
})

test('parseJudgement rejects bad ratings and conflicting flags', () => {
	assert.match(ratings.parseJudgement({ rating: 11 }).error, /1-10/)
	assert.match(ratings.parseJudgement({ rating: 6.5 }).error, /1-10/)
	assert.match(ratings.parseJudgement({ unseen: true, notInterested: true }).error, /exclusive/)
	assert.match(ratings.parseJudgement({ dismissed: true, notInterested: true }).error, /exclusive/)
})

test('notInterested is stored and kept out of the household ratings', () => {
	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', { notInterested: true })

	assert.equal(ratings.forProfile('alex').tt1.notInterested, true)
	assert.deepEqual(ratings.householdRatings(), {})
})

test('parseJudgement accepts verdicts and the holdout flag', () => {
	assert.deepEqual(ratings.parseJudgement({ verdict: 'loved' }), { judgement: { verdict: 'loved' } })
	assert.deepEqual(ratings.parseJudgement({ verdict: 'want', holdout: true }), { judgement: { verdict: 'want', holdout: true } })
	assert.deepEqual(ratings.parseJudgement({ notInterested: true, holdout: true }), { judgement: { notInterested: true, holdout: true } })
	assert.match(ratings.parseJudgement({ verdict: 'meh' }).error, /verdict must be one of/)
	assert.match(ratings.parseJudgement({ verdict: 'loved', rating: 9 }).error, /exclusive/)
	assert.match(ratings.parseJudgement({ verdict: 'loved', notInterested: true }).error, /exclusive/)
	assert.match(ratings.parseJudgement({ rating: 9, unseen: true }).error, /exclusive/)
})

test('parseJudgement accepts the "maybe" verdict for unseen titles', () => {
	assert.deepEqual(ratings.parseJudgement({ verdict: 'maybe', holdout: true }), { judgement: { verdict: 'maybe', holdout: true } })
})

test('parseJudgement keeps the source of a Feedback pick', () => {
	assert.deepEqual(ratings.parseJudgement({ verdict: 'want', source: 'explore' }), { judgement: { verdict: 'want', source: 'explore' } })
	assert.deepEqual(ratings.parseJudgement({ notInterested: true, source: 'engine' }), { judgement: { notInterested: true, source: 'engine' } })
	assert.match(ratings.parseJudgement({ verdict: 'want', source: 'tv' }).error, /source must be one of/)
})
