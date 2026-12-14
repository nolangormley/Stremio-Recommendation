const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const { checkTitles, parseQuery } = require('../lib/check')
const { matchingKeywords, keywordWarning } = require('../lib/contentWarnings')
const { DEFAULT_SETTINGS } = require('../lib/warningSettings')

const DAY_MS = 24 * 60 * 60 * 1000
const keywords = (...names) => names.map((name, index) => ({ id: index, name }))

function fakeTmdb({ results, details = {}, failing = [] }) {
	const calls = []
	return {
		calls,
		searchMulti: async (query) => {
			calls.push(`search:${query}`)
			return { results }
		},
		details: async (tmdbType, tmdbId, append) => {
			calls.push(`details:${tmdbType}/${tmdbId}`)
			assert.equal(append, 'keywords,external_ids')
			if (failing.includes(tmdbId)) throw new Error('TMDB 503')
			return details[`${tmdbType}:${tmdbId}`]
		}
	}
}

const SEARCH = [
	{ media_type: 'movie', id: 1, title: 'The Accused', release_date: '1988-10-14', poster_path: '/a.jpg', overview: 'A trial.' },
	{ media_type: 'person', id: 5, name: 'Jodie Foster' },
	{ media_type: 'tv', id: 2, name: 'A Show', first_air_date: '2019-01-01', poster_path: null },
	{ media_type: 'movie', id: 3, title: 'No Keywords', release_date: '' }
]
const DETAILS = {
	'movie:1': { imdb_id: 'tt0094608', keywords: { keywords: keywords('rape', 'trial', 'rape and revenge') } },
	'tv:2': { external_ids: { imdb_id: 'tt200' }, keywords: { results: keywords('sitcom', 'grape') } },
	'movie:3': { imdb_id: null, keywords: { keywords: [] } }
}

beforeEach(() => {
	fs.rmSync(path.join(cacheDir, 'check-details.json'), { force: true })
	fs.rmSync(path.join(cacheDir, 'ddd'), { recursive: true, force: true })
})

function writeDdd(record) {
	fs.mkdirSync(path.join(cacheDir, 'ddd'), { recursive: true })
	fs.writeFileSync(path.join(cacheDir, 'ddd', `${record.imdb_id}.json`), JSON.stringify(record))
}

test('matchingKeywords uses the engine rules: whole words and the keyword list', () => {
	const input = ['rape and revenge', 'grape', 'drape', 'skyscraper', 'sexual abuse', 'sexual humor', 'statutory rape', 'rape']
	assert.deepEqual(matchingKeywords(input), ['rape', 'rape and revenge', 'sexual abuse', 'statutory rape'])
	assert.deepEqual(matchingKeywords(['sexuality', 'incest', 'revenge']), [])
	const { levels } = DEFAULT_SETTINGS
	assert.deepEqual(keywordWarning(matchingKeywords(['sexual abuse', 'rape']), levels), { topic: 'sexual assault', level: 'rape', source: 'TMDB keyword: rape, sexual abuse' })
	assert.equal(keywordWarning(['attempted rape'], levels).level, 'sexual_assault')
	assert.equal(keywordWarning([], levels), null)
	assert.equal(keywordWarning(['rape'], { ...levels, tmdb_rape: null }), null)
})

test('parseQuery accepts 1-100 characters', () => {
	assert.deepEqual(parseQuery('  the accused '), { query: 'the accused' })
	assert.ok(parseQuery('   ').error)
	assert.ok(parseQuery(undefined).error)
	assert.ok(parseQuery('x'.repeat(101)).error)
})

test('checkTitles flags movies and series from their TMDB keywords, and skips people', async () => {
	const tmdbClient = fakeTmdb({ results: SEARCH, details: DETAILS })
	const [accused, show, bare] = await checkTitles('accused', tmdbClient)

	assert.deepEqual(accused, {
		id: 'tt0094608',
		tmdbId: 1,
		type: 'movie',
		name: 'The Accused',
		year: 1988,
		overview: 'A trial.',
		poster: 'https://image.tmdb.org/t/p/w185/a.jpg',
		keywordsChecked: 3,
		keywords: ['rape', 'rape and revenge'],
		warnings: [{ topic: 'sexual assault', level: 'rape', source: 'TMDB keyword: rape, rape and revenge' }],
		links: {
			imdb: 'https://www.imdb.com/title/tt0094608/',
			rottenTomatoes: 'https://www.rottentomatoes.com/search?search=The%20Accused'
		},
		label: null,
		ddd: null,
		ucm: null
	})
	assert.equal(show.type, 'series')
	assert.equal(show.id, 'tt200')
	assert.equal(show.year, 2019)
	assert.equal(show.poster, null)
	assert.deepEqual(show.warnings, [])
	assert.equal(show.keywordsChecked, 2)
	assert.equal(bare.keywordsChecked, 0)
	assert.equal(bare.year, null)
	assert.equal(bare.links, null)
	assert.ok(!tmdbClient.calls.includes('details:person/5'))
})

test('checkTitles caches details and fetches them again after 30 days', async () => {
	const tmdbClient = fakeTmdb({ results: SEARCH, details: DETAILS })
	const now = Date.now()
	await checkTitles('accused', tmdbClient, { now })
	await checkTitles('accused', tmdbClient, { now: now + DAY_MS })
	assert.equal(tmdbClient.calls.filter((call) => call.startsWith('details:')).length, 3)

	await checkTitles('accused', tmdbClient, { now: now + 31 * DAY_MS })
	assert.equal(tmdbClient.calls.filter((call) => call.startsWith('details:')).length, 6)
})

test('a TMDB failure for one title marks it not checked and keeps the others', async () => {
	const [accused, show] = await checkTitles('accused', fakeTmdb({ results: SEARCH, details: DETAILS, failing: [2] }))
	assert.equal(accused.warnings.length, 1)
	assert.equal(show.keywordsChecked, null)
	assert.deepEqual(show.warnings, [])

	const retry = fakeTmdb({ results: SEARCH, details: DETAILS })
	await checkTitles('accused', retry)
	assert.deepEqual(retry.calls, ['search:accused', 'details:tv/2'])
})

test('a result without an IMDb id does not report Unconsenting Media as not found', async () => {
	fs.writeFileSync(path.join(cacheDir, 'ucm.json'), JSON.stringify({ items: {} }))
	const [, , bare] = await checkTitles('accused', fakeTmdb({ results: SEARCH, details: DETAILS }))
	assert.equal(bare.id, null)
	assert.equal(bare.ucm, null)
	assert.equal(bare.ddd, null)
})

test('concurrent checkTitles calls keep both cache entries', async () => {
	const gates = []
	const client = {
		searchMulti: async (query) => ({ results: [{ media_type: 'movie', id: query === 'one' ? 1 : 2, title: query }] }),
		details: (tmdbType, tmdbId) => new Promise((resolve) => gates.push(() => resolve({ imdb_id: `tt${tmdbId}`, keywords: { keywords: [] } })))
	}
	const first = checkTitles('one', client)
	const second = checkTitles('two', client)
	const waitFor = async (count) => {
		for (let attempt = 0; attempt < 50 && gates.length < count; attempt++) await new Promise((resolve) => setTimeout(resolve, 1))
	}
	await waitFor(1)
	assert.equal(gates.length, 1)
	gates[0]()
	await waitFor(2)
	gates[1]()
	await Promise.all([first, second])
	const entries = JSON.parse(fs.readFileSync(path.join(cacheDir, 'check-details.json'), 'utf8'))
	assert.deepEqual(Object.keys(entries).sort(), ['movie:1', 'movie:2'])
})

test('checkTitles lets decisive DDD votes replace the keywords, and looks up titles on request', async () => {
	const fetched = []
	const fetchDdd = async (titles) => {
		fetched.push(...titles)
		writeDdd({ imdb_id: 'tt0094608', ddd_id: 15814, fetched_at: new Date().toISOString(),
			topics: { 182: { yes: 11, no: 1, severity: { Implied: 1, Groping: 0, Explicit: 6 } } } })
		writeDdd({ imdb_id: 'tt200', ddd_id: null, fetched_at: new Date().toISOString() })
	}
	const tmdbClient = fakeTmdb({ results: SEARCH, details: DETAILS })
	const first = await checkTitles('accused', tmdbClient, { fetchDdd })
	assert.deepEqual(fetched, [])
	assert.equal(first[0].ddd, null)

	const [accused, show] = await checkTitles('accused', tmdbClient, { lookUpDdd: true, fetchDdd })
	assert.deepEqual(fetched.map((title) => title.id), ['tt0094608', 'tt200'])
	assert.deepEqual(fetched[0], { id: 'tt0094608', name: 'The Accused', year: 1988, kind: 'movie' })
	assert.deepEqual(accused.warnings, [{
		topic: 'sexual assault',
		level: 'rape',
		source: 'TMDB keyword: rape, rape and revenge; 11 of 12 DDD voters; severity votes: implied 1, explicit 6',
		url: 'https://www.doesthedogdie.com/media/15814'
	}])
	assert.deepEqual(accused.ddd, { found: true, url: 'https://www.doesthedogdie.com/media/15814', yes: 11, no: 1 })
	assert.deepEqual(show.ddd, { found: false })
})
