const path = require('path')
const cache = require('./cache')

const ENGINE_DIR = path.join(__dirname, '..', 'engine')

const FILES = Object.freeze({
	PICKS: 'engine-picks.json',
	EXCLUDE: 'engine-exclude.json',
	HISTORY: 'engine-history.json',
	FORMAT_LABELS: 'format-labels.json',
	RATINGS: 'ratings.json',
	DDD_DIR: 'ddd',
	UCM: 'ucm.json',
	WARNING_OVERRIDES: 'warning-overrides.json',
	QUESTIONS: 'questions.json',
	DECK_POOL: 'deck-pool.json',
	CHECK_DETAILS: 'check-details.json',
	CARD_DETAILS: 'card-details.json',
	TEST_SETS: 'test-sets.json',
	BACKUP_STATE: 'backup-state.json'
})

const SEEN_VERDICTS = new Set(['loved', 'fine', 'disliked'])

const cachePath = (name) => path.join(cache.CACHE_DIR, name)

const engineArgs = (...args) => ['--directory', ENGINE_DIR, 'run', 'engine', ...args]

module.exports = { ENGINE_DIR, FILES, SEEN_VERDICTS, cachePath, engineArgs }
