const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const ddd = require('../lib/ddd')
const ucm = require('../lib/ucm')
const { resolveWarnings, withWarningSources } = require('../lib/warningSources')
const overrides = require('../lib/warningOverrides')

const { DEFAULT_SETTINGS } = require('../lib/warningSettings')

function writeDdd(imdbId, yes, no, severity) {
	fs.mkdirSync(ddd.DIR, { recursive: true })
	const record = { imdb_id: imdbId, ddd_id: 7, fetched_at: new Date().toISOString(), topics: { 182: { yes, no, ...(severity ? { severity } : {}) } } }
	fs.writeFileSync(path.join(ddd.DIR, `${imdbId}.json`), JSON.stringify(record))
}

function writeUcm(items) {
	fs.writeFileSync(ucm.FILE, JSON.stringify({ fetched_at: new Date().toISOString(), items }))
	const later = new Date(Date.now() + Math.random() * 1e6)
	fs.utimesSync(ucm.FILE, later, later)
}

beforeEach(() => {
	for (const file of fs.readdirSync(cacheDir)) fs.rmSync(path.join(cacheDir, file), { recursive: true })
})

test('withWarningSources reads the cached DDD record of each card', () => {
	writeDdd('tt1', 9, 0, { Explicit: 6 })
	const cards = withWarningSources([{ id: 'tt1', keywords: [] }, { id: 'tt2', keywords: ['rape'] }, { id: 'tt3' }])
	assert.deepEqual(cards.map((card) => card.warnings.map((warning) => warning.level)), [['sexual_assault'], ['rape'], []])
	assert.equal(cards[0].warnings[0].source, '9 of 9 DDD voters; severity votes: explicit 6')
})

test('an Unconsenting Media entry beats DDD votes, and a household label beats both', () => {
	writeDdd('tt1', 23, 0, { Explicit: 23 })
	writeDdd('tt2', 9, 0, { Explicit: 6 })
	writeUcm({
		tt1: { imdb_id: 'tt1', ucm_id: 1, flags: ['rape_mentioned', 'rape_offscreen'], url: 'https://www.unconsentingmedia.org/items/1' },
		tt2: { imdb_id: 'tt2', ucm_id: 2, flags: ['incest'], url: 'https://www.unconsentingmedia.org/items/2' },
		tt3: { imdb_id: 'tt3', ucm_id: 3, flags: ['no_rape'], url: 'https://www.unconsentingmedia.org/items/3' }
	})
	assert.equal(resolveWarnings('tt1', [])[0].level, 'implied')
	assert.equal(resolveWarnings('tt2', [])[0].source, '9 of 9 DDD voters; severity votes: explicit 6')
	assert.deepEqual(resolveWarnings('tt3', ['rape']), [])

	overrides.saveOverride('tt1', 'none', 'ngormley')
	assert.deepEqual(resolveWarnings('tt1', []), [])
})

test('a source that is off is skipped, also its clears', () => {
	writeDdd('tt1', 9, 0, { Explicit: 6 })
	writeUcm({ tt1: { imdb_id: 'tt1', ucm_id: 1, flags: ['no_rape'], url: 'https://www.unconsentingmedia.org/items/1' } })
	const settings = (sources) => ({ ...DEFAULT_SETTINGS, sources: { ...DEFAULT_SETTINGS.sources, ...sources } })
	assert.deepEqual(resolveWarnings('tt1', ['rape']), [])
	assert.equal(resolveWarnings('tt1', ['rape'], settings({ ucm: false }))[0].source, 'TMDB keyword: rape; 9 of 9 DDD voters; severity votes: explicit 6')
	assert.equal(resolveWarnings('tt1', ['rape'], settings({ ucm: false, ddd: false }))[0].source, 'TMDB keyword: rape')
	assert.deepEqual(resolveWarnings('tt1', ['rape'], settings({ ucm: false, ddd: false, tmdb: false })), [])
	assert.equal(resolveWarnings('tt1', ['rape'], settings({ ucm: false, tmdb: false }))[0].level, 'sexual_assault')
})
