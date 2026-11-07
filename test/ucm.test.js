const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const { useTempCache } = require('./tempCache')

useTempCache()
const ucm = require('../lib/ucm')

const { DEFAULT_SETTINGS } = require('../lib/warningSettings')

function record(imdbId, ...flags) {
	return { imdb_id: imdbId, ucm_id: 7, flags: flags.sort(), url: 'https://www.unconsentingmedia.org/items/7' }
}

function writeItems(...records) {
	fs.writeFileSync(ucm.FILE, JSON.stringify({ fetched_at: new Date().toISOString(), items: Object.fromEntries(records.map((item) => [item.imdb_id, item])) }))
	// A new mtime, so that readRecord parses the file again.
	const later = new Date(Date.now() + Math.random() * 1e6)
	fs.utimesSync(ucm.FILE, later, later)
}

beforeEach(() => fs.rmSync(ucm.FILE, { force: true }))

test('verdict matches the engine rule: the first flag in the level order decides', () => {
	assert.equal(ucm.verdict(record('tt1', 'rape_onscreen', 'attempted_rape')).level, 'rape')
	assert.equal(ucm.verdict(record('tt1', 'attempted_rape', 'rape_offscreen')).level, 'sexual_assault')
	assert.equal(ucm.verdict(record('tt1', 'sexual_harassment')), null)
	assert.equal(ucm.verdict(record('tt1', 'sexual_harassment', 'rape_mentioned')).level, 'implied')
	assert.equal(ucm.verdict(record('tt1', 'rape_offscreen', 'rape_mentioned')).level, 'implied')
	assert.equal(ucm.verdict(record('tt1', 'no_rape', 'rape_mentioned')).level, 'implied')
	assert.equal(ucm.verdict(record('tt1', 'no_rape')).level, null)
	assert.equal(ucm.verdict(record('tt1', 'incest')), null)
	assert.equal(ucm.verdict(null), null)
})

test('toWarning names the flags in order and links the entry', () => {
	assert.deepEqual(ucm.toWarning(ucm.verdict(record('tt1', 'rape_mentioned', 'rape_offscreen'))), {
		topic: 'sexual assault',
		level: 'implied',
		source: 'Unconsenting Media: rape off screen, rape mentioned',
		url: 'https://www.unconsentingmedia.org/items/7'
	})
})

test('readRecord reads the synced file and sees a new sync', () => {
	assert.equal(ucm.readRecord('tt1'), null)
	writeItems(record('tt1', 'rape_onscreen'))
	assert.deepEqual(ucm.readRecord('tt1').flags, ['rape_onscreen'])
	writeItems(record('tt1', 'no_rape'))
	assert.deepEqual(ucm.readRecord('tt1').flags, ['no_rape'])
	assert.equal(ucm.readRecord('tt2'), null)
})

test('ucmStatus is null before the first sync, then found or not found', () => {
	assert.equal(ucm.ucmStatus(null), null)
	writeItems(record('tt1', 'sexual_harassment'))
	assert.deepEqual(ucm.ucmStatus(ucm.readRecord('tt1')), {
		found: true, url: 'https://www.unconsentingmedia.org/items/7', flags: 'Unconsenting Media: sexual harassment'
	})
	assert.deepEqual(ucm.ucmStatus(ucm.readRecord('tt2')), { found: false })
})

test('runSync runs the engine command and logs its summary', async () => {
	const calls = []
	const exec = async (command, args) => {
		calls.push([command, args])
		return { stdout: 'ucm: 13,000 entries with an IMDb id, 271 requests\nother\ncontent_warnings: 1 titles flagged\n' }
	}
	const lines = []
	await ucm.runSync({ exec, log: (line) => lines.push(line) })
	assert.equal(calls[0][0], 'uv')
	assert.deepEqual(calls[0][1].slice(2, 6), ['run', 'engine', 'ucm', '--cache'])
	assert.deepEqual(lines, ['Unconsenting Media sync: ucm: 13,000 entries with an IMDb id, 271 requests | content_warnings: 1 titles flagged'])
})

test('the settings set the level of each flag, and the most severe level decides', () => {
	const levels = (changes) => ({ ...DEFAULT_SETTINGS.levels, ...changes })
	assert.equal(ucm.verdict(record('tt1', 'sexual_harassment'), levels({ ucm_sexual_harassment: 'implied' })).level, 'implied')
	assert.equal(ucm.verdict(record('tt1', 'sexual_harassment', 'rape_mentioned'), levels({ ucm_sexual_harassment: 'sexual_assault' })).level, 'sexual_assault')
	assert.equal(ucm.verdict(record('tt1', 'rape_mentioned', 'rape_onscreen'), levels({ ucm_rape_onscreen: null })).level, 'implied')
	assert.equal(ucm.verdict(record('tt1', 'rape_onscreen'), levels({ ucm_rape_onscreen: null })), null)
})
