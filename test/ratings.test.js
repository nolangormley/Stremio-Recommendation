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

test('isValidProfileName rejects empty, long, odd and reserved names', () => {
	assert.equal(ratings.isValidProfileName('sam'), true)
	assert.equal(ratings.isValidProfileName('   '), false)
	assert.equal(ratings.isValidProfileName('x'.repeat(25)), false)
	assert.equal(ratings.isValidProfileName('<script>'), false)
	assert.equal(ratings.isValidProfileName(undefined), false)
	assert.equal(ratings.isValidProfileName('household'), false)
	assert.equal(ratings.isValidProfileName('Household'), false)
	assert.equal(ratings.isValidProfileName('__proto__'), false)
})

test('profile names that are prototype keys stay own properties', () => {
	ratings.createProfile('constructor')
	ratings.judge('constructor', 'tt1', { rating: 8 })
	assert.equal(ratings.forProfile('constructor').tt1.rating, 8)
	assert.deepEqual(ratings.forProfile('toString'), {})
})

test('effectiveRating averages the first rating and its re-rates', () => {
	assert.equal(ratings.effectiveRating({ rating: 7 }), 7)
	assert.equal(ratings.effectiveRating({ rating: 7, rerates: [{ rating: 9 }] }), 8)
	assert.equal(ratings.effectiveRating({ rating: 7, rerates: [{ rating: 9 }, { rating: 5 }] }), 7)
	assert.equal(ratings.effectiveRating({ notInterested: true }), null)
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

test('parseJudgement requires an explicit judgement or an explicit null clear', () => {
	assert.match(ratings.parseJudgement({}).error, /required/)
	assert.match(ratings.parseJudgement({ unseen: false }).error, /required/)
	assert.match(ratings.parseJudgement({ raitng: 8 }).error, /required/)
	assert.match(ratings.parseJudgement({ holdout: true }).error, /required/)
	assert.match(ratings.parseJudgement({ rating: null, unseen: true }).error, /exclusive/)
	assert.deepEqual(ratings.parseJudgement({ rating: null }), { judgement: null })
})

test('notInterested is stored', () => {
	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', { notInterested: true })

	assert.equal(ratings.forProfile('alex').tt1.notInterested, true)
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
	assert.deepEqual(ratings.parseJudgement({ verdict: 'want', source: 'live' }), { judgement: { verdict: 'want', source: 'live' } })
	assert.match(ratings.parseJudgement({ verdict: 'want', source: 'tv' }).error, /source must be one of/)
})

test('parseJudgement persists the fixed test-set marker and stores it', () => {
	assert.deepEqual(
		ratings.parseJudgement({ verdict: 'want', holdout: true, testSet: true }),
		{ judgement: { verdict: 'want', holdout: true, testSet: true } }
	)
	assert.deepEqual(ratings.parseJudgement({ verdict: 'loved', testSet: true }), { judgement: { verdict: 'loved', testSet: true } })
	assert.deepEqual(ratings.parseJudgement({ verdict: 'want', testSet: false }), { judgement: { verdict: 'want' } })

	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', ratings.parseJudgement({ verdict: 'want', holdout: true, testSet: true }).judgement)
	const stored = ratings.forProfile('alex').tt1
	assert.equal(stored.holdout, true)
	assert.equal(stored.testSet, true)
})

test('a pass keeps an existing want and records passAt, and undo restores the want', () => {
	ratings.createProfile('alex')
	const want = ratings.judge('alex', 'tt1', ratings.parseJudgement({ verdict: 'want', source: 'live' }).judgement)
	const passed = ratings.judge('alex', 'tt1', ratings.parseJudgement({ verdict: 'pass', source: 'live' }).judgement)

	assert.equal(passed.verdict, 'want')
	assert.equal(passed.ratedAt, want.ratedAt)
	assert.equal(passed.source, 'live')
	assert.equal(typeof passed.passAt, 'string')
	assert.deepEqual(ratings.forProfile('alex').tt1, passed)

	const restored = ratings.undoJudgement('alex', 'tt1')
	assert.deepEqual(restored, want)
	assert.deepEqual(ratings.forProfile('alex').tt1, want)
})

test('a pass over a non-want judgement stores the pass verdict', () => {
	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', ratings.parseJudgement({ verdict: 'want', holdout: true, testSet: true }).judgement)
	ratings.judge('alex', 'tt2', ratings.parseJudgement({ rating: 7 }).judgement)
	const passed = ratings.judge('alex', 'tt2', ratings.parseJudgement({ verdict: 'pass', source: 'live' }).judgement)
	assert.equal(passed.verdict, 'pass')
	assert.equal(passed.source, 'live')
	assert.equal(passed.rating, undefined)

	// A later want clears an older pass time instead of inheriting it.
	ratings.judge('alex', 'tt3', ratings.parseJudgement({ verdict: 'want', source: 'live' }).judgement)
	ratings.judge('alex', 'tt3', ratings.parseJudgement({ verdict: 'pass', source: 'live' }).judgement)
	const wantedAgain = ratings.judge('alex', 'tt3', ratings.parseJudgement({ verdict: 'want', source: 'live' }).judgement)
	assert.equal(wantedAgain.verdict, 'want')
	assert.equal(wantedAgain.passAt, undefined)
})

test('rerate adds a second rating next to the first, and null removes the last one', () => {
	ratings.createProfile('rerater')
	assert.ok(ratings.rerate('rerater', 'tt1', 7).error)
	ratings.judge('rerater', 'tt1', { rating: 7 })
	assert.ok(ratings.rerate('rerater', 'tt1', 11).error)

	ratings.rerate('rerater', 'tt1', 5)
	const { judgement } = ratings.rerate('rerater', 'tt1', 6)
	assert.equal(judgement.rating, 7)
	assert.deepEqual(judgement.rerates.map((entry) => entry.rating), [5, 6])

	ratings.rerate('rerater', 'tt1', null)
	ratings.rerate('rerater', 'tt1', null)
	assert.deepEqual(ratings.forProfile('rerater').tt1.rating, 7)
	assert.equal(ratings.forProfile('rerater').tt1.rerates, undefined)
})

test('compare stores the winner, a tie, and removes an answer on undo', () => {
	ratings.createProfile('pairs')
	ratings.judge('pairs', 'tt1', { rating: 7 })
	assert.ok(ratings.compare('pairs', 'tt1', 'tt2', 'first').error)
	ratings.judge('pairs', 'tt2', { rating: 7 })
	assert.ok(ratings.compare('pairs', 'tt1', 'tt2', 'best').error)
	assert.ok(ratings.compare('pairs', 'tt1', 'tt1', 'first').error)
	assert.ok(ratings.compare('pairs', 'tt1', 'tt2').error)

	ratings.compare('pairs', 'tt1', 'tt2', 'second')
	assert.deepEqual(ratings.forProfile('pairs').tt2.beats, ['tt1'])
	ratings.compare('pairs', 'tt1', 'tt2', 'tie')
	assert.equal(ratings.forProfile('pairs').tt2.beats, undefined)
	assert.deepEqual(ratings.forProfile('pairs').tt1.ties, ['tt2'])
	ratings.compare('pairs', 'tt1', 'tt2', null)
	assert.equal(ratings.forProfile('pairs').tt1.ties, undefined)
	assert.equal(ratings.forProfile('pairs').tt1.rating, 7)
})

test('undoJudgement puts back the judgement that the last judge call replaced', () => {
	ratings.createProfile('alex')
	const want = ratings.judge('alex', 'tt1', { verdict: 'want' })
	ratings.judge('alex', 'tt1', { rating: 8 })

	assert.deepEqual(ratings.undoJudgement('alex', 'tt1'), want)
	assert.deepEqual(ratings.forProfile('alex').tt1, want)
})

test('undoJudgement clears a title that had no judgement before', () => {
	ratings.createProfile('alex')
	ratings.judge('alex', 'tt1', { rating: 8 })

	assert.equal(ratings.undoJudgement('alex', 'tt1'), null)
	assert.deepEqual(ratings.forProfile('alex'), {})
})

test('undoJudgement goes back one step only, and keeps profiles apart', () => {
	ratings.createProfile('alex')
	ratings.createProfile('sam')
	ratings.judge('alex', 'tt1', { unseen: true })
	ratings.judge('sam', 'tt1', { rating: 3 })
	ratings.judge('alex', 'tt1', { rating: 8 })

	ratings.undoJudgement('alex', 'tt1')
	assert.equal(ratings.forProfile('alex').tt1.unseen, true)
	ratings.undoJudgement('alex', 'tt1')
	assert.equal(ratings.forProfile('alex').tt1, undefined)
	assert.equal(ratings.forProfile('sam').tt1.rating, 3)
})
