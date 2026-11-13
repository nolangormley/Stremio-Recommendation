const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const cache = require('../lib/cache')

test('read gives null for a file that does not exist', () => {
	assert.equal(cache.read('missing.json'), null)
})

test('write stores the data and leaves no temporary file', () => {
	cache.write('data.json', { answer: 42 })
	assert.deepEqual(cache.read('data.json'), { answer: 42 })
	assert.deepEqual(fs.readdirSync(cacheDir), ['data.json'])
})

test('a write that fails keeps the old file', () => {
	cache.write('kept.json', { version: 1 })
	const circular = {}
	circular.self = circular
	assert.throws(() => cache.write('kept.json', circular))
	assert.deepEqual(cache.read('kept.json'), { version: 1 })
})

test('write replaces the file in one step, so an open reader keeps the old content', () => {
	cache.write('swap.json', { version: 1 })
	const reader = fs.openSync(path.join(cacheDir, 'swap.json'), 'r')
	cache.write('swap.json', { version: 2 })
	const old = fs.readFileSync(reader, 'utf8')
	fs.closeSync(reader)
	assert.deepEqual(JSON.parse(old), { version: 1 })
	assert.deepEqual(cache.read('swap.json'), { version: 2 })
})
