const { test } = require('node:test')
const assert = require('node:assert/strict')
const { MANIFEST_CONFIG, warningSettings } = require('../lib/addonConfig')
const { DEFAULT_SETTINGS } = require('../lib/warningSettings')

test('warningSettings maps the choices to levels and sources', () => {
	const settings = warningSettings({ use_ddd: 'Ignore', ucm_sexual_harassment: 'Sexual assault', tmdb_rape: 'No warning', ddd_implied: 'Rape' })
	assert.deepEqual(settings.sources, { ucm: true, ddd: false, tmdb: true })
	assert.equal(settings.levels.ucm_sexual_harassment, 'sexual_assault')
	assert.equal(settings.levels.tmdb_rape, null)
	assert.equal(settings.levels.ddd_implied, 'rape')
	assert.equal(settings.levels.ucm_rape_onscreen, 'rape')
})

test('warningSettings gives the defaults for a missing, broken or unknown config', () => {
	for (const config of [undefined, false, {}, { use_ucm: 'maybe', tmdb_rape: 'loud', toString: 'Rape' }]) {
		assert.deepEqual(warningSettings(config), DEFAULT_SETTINGS)
	}
})

test('each select defaults to the current rule', () => {
	const defaults = Object.fromEntries(MANIFEST_CONFIG.map((field) => [field.key, field.default]))
	assert.equal(defaults.use_ucm, 'Use')
	assert.equal(defaults.ucm_rape_onscreen, 'Rape')
	assert.equal(defaults.ucm_sexual_harassment, 'No warning')
	assert.equal(defaults.ddd_implied, 'Implied')
	assert.equal(defaults.ddd_unclear, 'Sexual assault')
	assert.equal(defaults.tmdb_other, 'Sexual assault')
	for (const field of MANIFEST_CONFIG) assert.ok(field.options.includes(field.default), field.key)
})
