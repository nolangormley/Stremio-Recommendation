const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const ddd = require('../lib/ddd')
const { DEFAULT_SETTINGS } = require('../lib/warningSettings')

const DAY_MS = 24 * 60 * 60 * 1000
const keywordWarning = { topic: 'sexual assault', level: 'rape', source: 'TMDB keyword: rape' }

function record(imdbId, yes, no, severity, fetchedAt = new Date().toISOString()) {
	return { imdb_id: imdbId, ddd_id: 7, fetched_at: fetchedAt, topics: { 182: { yes, no, ...(severity ? { severity } : {}) } } }
}

function writeRecord(data) {
	fs.mkdirSync(ddd.DIR, { recursive: true })
	fs.writeFileSync(path.join(ddd.DIR, `${data.imdb_id}.json`), JSON.stringify(data))
}

beforeEach(() => {
	fs.rmSync(path.join(cacheDir, 'ddd'), { recursive: true, force: true })
	process.env.DDD_API_KEY = 'test-key'
})

test('verdict matches the engine rule: two yes votes and no fewer yes than no flag; two no votes clear', () => {
	assert.equal(ddd.verdict(record('tt1', 11, 0, { Implied: 0, Groping: 0, Explicit: 6 })).level, 'sexual_assault')
	assert.equal(ddd.verdict(record('tt1', 9, 1, { Implied: 10, Groping: 0, Explicit: 5 })).level, 'sexual_assault')
	assert.equal(ddd.verdict(record('tt1', 5, 1, { Implied: 5, Groping: 0, Explicit: 1 })).level, 'implied')
	assert.equal(ddd.verdict(record('tt1', 3, 0, { Implied: 1, Groping: 5, Explicit: 0 })).level, 'sexual_assault')
	assert.equal(ddd.verdict(record('tt1', 7, 2, { Implied: 1, Groping: 0, Explicit: 2 })).level, 'sexual_assault')
	assert.equal(ddd.verdict(record('tt1', 2, 2)).level, 'sexual_assault')
	assert.equal(ddd.verdict(record('tt1', 0, 3)).level, null)
	assert.equal(ddd.verdict(record('tt1', 1, 0)), null)
	assert.equal(ddd.verdict({ imdb_id: 'tt1', ddd_id: null }), null)
	assert.equal(ddd.verdict(null), null)
})

test('toWarning gives the DDD warning with its votes and link', () => {
	assert.deepEqual(ddd.toWarning(ddd.verdict(record('tt1', 4, 0, { Implied: 5, Explicit: 0 }))), {
		topic: 'sexual assault',
		level: 'implied',
		source: '4 of 4 DDD voters; severity votes: implied 5',
		url: 'https://www.doesthedogdie.com/media/7'
	})
})

test('verdict takes the level of the severity category from the settings, and a category without a level does not decide', () => {
	const levels = { ...DEFAULT_SETTINGS.levels, ddd_explicit: 'rape', ddd_implied: null }
	assert.equal(ddd.verdict(record('tt1', 9, 0, { Explicit: 6 }), levels).level, 'rape')
	assert.equal(ddd.verdict(record('tt1', 9, 0, { Implied: 6 }), levels), null)
	assert.equal(ddd.verdict(record('tt1', 0, 3), levels).level, null)
})

test('a keyword that names rape stays rape when DDD shows an assault, but not when DDD says implied', () => {
	assert.deepEqual(ddd.toWarning(ddd.verdict(record('tt1', 9, 0, { Explicit: 6 })), keywordWarning), {
		topic: 'sexual assault',
		level: 'rape',
		source: 'TMDB keyword: rape; 9 of 9 DDD voters; severity votes: explicit 6',
		url: 'https://www.doesthedogdie.com/media/7'
	})
	assert.equal(ddd.toWarning(ddd.verdict(record('tt1', 9, 0, { Implied: 6 })), keywordWarning).level, 'implied')
})

test('readRecord rejects ids that are not IMDb ids', () => {
	assert.equal(ddd.readRecord('../ratings'), null)
	assert.equal(ddd.readRecord(undefined), null)
})

test('readRecord parses a record again only when its file changes', () => {
	const file = path.join(ddd.DIR, 'tt7.json')
	writeRecord(record('tt7', 2, 0))
	const original = fs.readFileSync
	let reads = 0
	fs.readFileSync = (...args) => {
		if (String(args[0]) === file) reads += 1
		return original(...args)
	}
	try {
		assert.equal(ddd.readRecord('tt7').ddd_id, 7)
		assert.equal(ddd.readRecord('tt7').ddd_id, 7)
		assert.equal(reads, 1)
		fs.writeFileSync(file, JSON.stringify(record('tt7', 9, 0, { Explicit: 6 })))
		const later = new Date(Date.now() + 5000)
		fs.utimesSync(file, later, later)
		assert.equal(ddd.readRecord('tt7').topics['182'].yes, 9)
		assert.equal(reads, 2)
		fs.rmSync(file)
		assert.equal(ddd.readRecord('tt7'), null)
	} finally {
		fs.readFileSync = original
	}
})

test('DDD and UCM engine jobs share one queue', async () => {
	const ucm = require('../lib/ucm')
	let release
	const gate = new Promise((resolve) => { release = resolve })
	const order = []
	const slow = async () => {
		order.push('ddd-start')
		await gate
		order.push('ddd-end')
		return { stdout: '' }
	}
	const first = ddd.fetchTitles([{ id: 'tt8' }], slow)
	const second = ucm.runSync({ exec: async () => { order.push('ucm'); return { stdout: '' } }, log: () => {} })
	await new Promise((resolve) => setTimeout(resolve, 10))
	assert.deepEqual(order, ['ddd-start'])
	release()
	await Promise.all([first, second])
	assert.deepEqual(order, ['ddd-start', 'ddd-end', 'ucm'])
})

test('fetchTitles asks the engine only for titles without a fresh record, one run at a time', async () => {
	writeRecord(record('tt1', 2, 0))
	writeRecord(record('tt2', 2, 0, null, new Date(Date.now() - 100 * DAY_MS).toISOString()))
	const runs = []
	let active = 0
	const exec = async (command, args) => {
		active += 1
		assert.equal(active, 1)
		await new Promise((resolve) => setTimeout(resolve, 5))
		runs.push(JSON.parse(args[args.indexOf('--titles') + 1]).map((title) => title.id))
		active -= 1
		return { stdout: '' }
	}
	const titles = [{ id: 'tt1' }, { id: 'tt2', name: 'Two', year: 2002, kind: 'movie' }, { id: 'tt3' }, { id: null }]
	await Promise.all([ddd.fetchTitles(titles, exec), ddd.fetchTitles([{ id: 'tt4' }], exec)])
	assert.deepEqual(runs, [['tt2', 'tt3'], ['tt4']])

	await ddd.fetchTitles([{ id: 'tt1' }], exec)
	delete process.env.DDD_API_KEY
	await ddd.fetchTitles([{ id: 'tt5' }], exec)
	assert.equal(runs.length, 2)
})

test('runBackfill runs engine ddd with the picks first and logs the summary lines', async () => {
	const lines = []
	let args
	const exec = async (command, commandArgs) => {
		args = commandArgs
		return { stdout: '5 titles to fetch\nddd: {fetched: 5}\ncontent_warnings: 2 by TMDB, 3 by DDD\n' }
	}
	await ddd.runBackfill({ exec, log: (line) => lines.push(line) })
	assert.deepEqual(args.slice(2, 5), ['run', 'engine', 'ddd'])
	assert.ok(args.includes('--picks'))
	assert.deepEqual(lines, ['DDD backfill: ddd: {fetched: 5} | content_warnings: 2 by TMDB, 3 by DDD'])
})
