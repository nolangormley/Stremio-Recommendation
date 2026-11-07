const { test } = require('node:test')
const assert = require('node:assert/strict')
const { MANIFEST_CONFIG, warningOptions } = require('../lib/addonConfig')

test('warningOptions maps each choice to a harassment level', () => {
	assert.deepEqual(warningOptions({ harassment: "Don't flag" }), { harassment: null })
	assert.deepEqual(warningOptions({ harassment: 'Implied' }), { harassment: 'implied' })
	assert.deepEqual(warningOptions({ harassment: 'Sexual assault' }), { harassment: 'sexual_assault' })
})

test('warningOptions gives the default for a missing, broken or unknown config', () => {
	for (const config of [undefined, false, {}, { harassment: 'loud' }]) assert.deepEqual(warningOptions(config), { harassment: null })
})

test('the select offers every choice and defaults to no flag', () => {
	const [field] = MANIFEST_CONFIG
	assert.deepEqual(field.options, ["Don't flag", 'Implied', 'Sexual assault'])
	assert.equal(field.default, "Don't flag")
})
