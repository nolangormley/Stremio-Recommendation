const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const overrides = require('../lib/warningOverrides')
const { resolveWarnings, withWarningSources } = require('../lib/warningSources')

const keywordWarning = { topic: 'sexual assault', level: 'rape', source: 'TMDB keyword: rape' }

beforeEach(() => {
	for (const file of fs.readdirSync(cacheDir)) fs.rmSync(path.join(cacheDir, file), { recursive: true })
})

test('parseOverride accepts the levels, "none" and null', () => {
	for (const level of ['rape', 'sexual_assault', 'implied', 'none']) assert.deepEqual(overrides.parseOverride({ level }), { level })
	assert.deepEqual(overrides.parseOverride({ level: null }), { level: null })
	assert.match(overrides.parseOverride({ level: 'explicit' }).error, /level must be one of/)
	assert.match(overrides.parseOverride({}).error, /level must be one of/)
})

test('a household label replaces the warnings, "none" removes them, and null clears the label', () => {
	overrides.saveOverride('tt1', 'sexual_assault', 'ngormley')
	assert.deepEqual(resolveWarnings('tt1', [keywordWarning]), [{ topic: 'sexual assault', level: 'sexual_assault', source: 'household label (ngormley)' }])

	overrides.saveOverride('tt1', 'none', 'ngormley')
	assert.deepEqual(resolveWarnings('tt1', [keywordWarning]), [])
	assert.deepEqual(resolveWarnings('tt2', [keywordWarning]), [keywordWarning])

	overrides.saveOverride('tt1', null, 'ngormley')
	assert.deepEqual(resolveWarnings('tt1', [keywordWarning]), [keywordWarning])
})

test('withWarningSources carries the household label for the pages', () => {
	overrides.saveOverride('tt1', 'implied', 'sam')
	const [labeled, plain] = withWarningSources([{ id: 'tt1', warnings: [] }, { id: 'tt2' }])
	assert.equal(labeled.label, 'implied')
	assert.equal(labeled.warnings[0].level, 'implied')
	assert.equal(plain.label, null)
	assert.deepEqual(plain.warnings, [])
})
