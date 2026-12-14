const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const engine = require('../lib/engine')
const { rotateDaily } = require('../lib/rotation')
const { trackOrigin } = require('../lib/poster')

const watchedItem = (id, state) => ({ _id: id, type: 'movie', state: { lastWatched: '2015-01-01T00:00:00Z', ...state } })

const PICKS = {
	profiles: {
		'Alex Q': { movie: [{ id: 'tt1', name: 'One', year: 2001, score: 0.5, because: ['Seed A', 'Seed B'] }], series: [] },
		sam: { movie: [], series: [{ id: 'tt2', name: 'Two', year: null, score: 0.4, because: [] }], dropin: [{ id: 'tt4', name: 'Four', year: 2010, score: 0.3, because: [] }] }
	},
	household: { movie: [{ id: 'tt3', name: 'Three', year: 2003, score: 0.3, because: ['Seed C'] }], series: [] }
}

test('watchedIds keeps every played IMDb title, however old, in the library or not', () => {
	const items = [
		watchedItem('tt1', { timesWatched: 1 }),
		watchedItem('tt2', { timesWatched: 0, flaggedWatched: 0, timeWatched: 5000 }),
		watchedItem('kitsu:3', { timesWatched: 4 }),
		{ ...watchedItem('tt4', { timesWatched: 1 }), removed: true, temp: true }
	]
	assert.deepEqual(engine.watchedIds(items), ['tt1', 'tt4'])
})

test('watchedHistory reports completion per watched title', () => {
	const items = [
		{ _id: 'tt1', type: 'movie', state: { lastWatched: '2026-01-01T00:00:00Z', flaggedWatched: 1, overallTimeWatched: 5_400_000, duration: 6_000_000 } },
		{ _id: 'tt2', type: 'movie', state: { lastWatched: '2026-01-01T00:00:00Z', timeWatched: 900_000, overallTimeWatched: 900_000 } },
		{ _id: 'tt3', type: 'series', state: { lastWatched: '2026-01-01T00:00:00Z', timesWatched: 4, overallTimeWatched: 12_000_000 } }
	]
	assert.deepEqual(engine.watchedHistory(items), [
		{ id: 'tt1', type: 'movie', minutes: 90, fraction: 0.9 },
		{ id: 'tt2', type: 'movie', minutes: 15, fraction: null },
		{ id: 'tt3', type: 'series', minutes: 200, episodes: 4 }
	])
})

test('catalogsFor adds a household catalog only for two or more profiles', () => {
	assert.deepEqual(engine.catalogsFor(['Alex Q']).map((catalog) => catalog.id), [
		'graph-movie-profile-alex-q',
		'graph-series-profile-alex-q',
		'graph-dropin-profile-alex-q',
		'graph-because-movie-profile-alex-q',
		'graph-because-series-profile-alex-q'
	])
	const ids = engine.catalogsFor(['Alex Q', 'sam']).map((catalog) => catalog.id)
	assert.equal(ids.length, 13)
	assert.ok(ids.includes('graph-movie-household'))
	assert.ok(ids.includes('graph-dropin-household'))
	assert.ok(!ids.some((id) => id.startsWith('graph-because') && id.endsWith('household')))
	assert.equal(engine.catalogsFor(['sam'])[0].name, 'Picks for sam')
	assert.deepEqual(engine.catalogsFor(['sam'])[2], {
		type: 'series',
		id: 'graph-dropin-profile-sam',
		name: 'Drop-in picks for sam',
		extra: [{ name: 'genre', options: engine.GENRE_OPTIONS, isRequired: false }]
	})
})

test('catalogsFor offers genre options on the Picks rows only', () => {
	const catalogs = engine.catalogsFor(['Alex Q', 'sam'])
	for (const catalog of catalogs.filter((entry) => !entry.id.startsWith('graph-because-'))) {
		assert.deepEqual(catalog.extra, [{ name: 'genre', options: engine.GENRE_OPTIONS, isRequired: false }])
	}
	for (const catalog of catalogs.filter((entry) => entry.id.startsWith('graph-because-'))) {
		assert.equal(catalog.extra, undefined)
	}
	assert.equal(engine.GENRE_OPTIONS.length, 22)
	assert.ok(engine.GENRE_OPTIONS.every((genre) => typeof genre === 'string' && genre))
})

test('metasFor reads the household labels once for the whole row', () => {
	const picks = {
		profiles: { sam: { movie: [
			{ id: 'tt1', name: 'One', year: 2001, because: ['Seed'] },
			{ id: 'tt2', name: 'Two', year: 2002, because: ['Seed'] },
			{ id: 'tt3', name: 'Three', year: 2003, because: ['Seed'] }
		], series: [] } }
	}
	const overridesFile = path.join(cacheDir, 'warning-overrides.json')
	fs.writeFileSync(overridesFile, JSON.stringify({ tt1: { level: 'implied', by: 'sam', labeledAt: new Date().toISOString() } }))
	const original = fs.readFileSync
	let reads = 0
	fs.readFileSync = (...args) => {
		if (String(args[0]) === overridesFile) reads += 1
		return original(...args)
	}
	try {
		const metas = engine.metasFor('graph-movie-profile-sam', picks)
		assert.equal(reads, 1)
		assert.match(metas.find((meta) => meta.id === 'tt1').description, /^Warning: implied/)
	} finally {
		fs.readFileSync = original
		fs.rmSync(overridesFile, { force: true })
	}
})

test('metasFor maps a profile catalog to Stremio metas', () => {
	assert.deepEqual(engine.metasFor('graph-movie-profile-alex-q', PICKS), [{
		id: 'tt1',
		type: 'movie',
		name: 'One',
		poster: 'https://images.metahub.space/poster/medium/tt1/img',
		releaseInfo: '2001',
		description: 'Because you liked Seed A, Seed B.'
	}])
	const [show] = engine.metasFor('graph-series-profile-sam', PICKS)
	assert.equal(show.releaseInfo, undefined)
	assert.equal(show.description, undefined)
})

test('metasFor puts the vibe in the description', () => {
	const picks = { profiles: { sam: { movie: [{ id: 'tt7', name: 'Seven', year: 1995, score: 1, because: ['Seed'], vibes: ['tense', 'grim'] }], series: [] } } }
	assert.equal(engine.metasFor('graph-movie-profile-sam', picks)[0].description, 'Because you liked Seed. Vibe: tense, grim.')
	const bare = { profiles: { sam: { movie: [{ id: 'tt8', name: 'Eight', year: null, score: 1, because: [], vibes: ['warm'] }], series: [] } } }
	assert.equal(engine.metasFor('graph-movie-profile-sam', bare)[0].description, 'Vibe: warm.')
})

test('metasFor names how the first seed links to the pick', () => {
	const picks = { profiles: { sam: { movie: [{ id: 'tt9', name: 'Nine', year: 2019, score: 1, because: ['The Witch', 'Hereditary'], link: 'director Robert Eggers' }], series: [] } } }
	assert.equal(engine.metasFor('graph-movie-profile-sam', picks)[0].description, 'Because you liked The Witch (director Robert Eggers), Hereditary.')
})

test('metasFor does not say "liked" for want-list seeds', () => {
	const picks = { profiles: { sam: { movie: [{ id: 'tt9', name: 'Nine', year: 2019, score: 1, because: ['Meru', 'The Alpinist'], link: 'director Jimmy Chin', becauseWanted: true }], series: [] } } }
	assert.equal(engine.metasFor('graph-movie-profile-sam', picks)[0].description, 'Because you want to watch Meru (director Jimmy Chin), The Alpinist.')
})

test('metasFor serves the drop-in row as series', () => {
	assert.deepEqual(engine.metasFor('graph-dropin-profile-sam', PICKS).map((meta) => [meta.id, meta.type]), [['tt4', 'series']])
	assert.deepEqual(engine.metasFor('graph-dropin-profile-alex-q', PICKS), [])
})

test('metasFor serves one favorite per day in a "Because ... liked" row', () => {
	const favorite = (seed, ids) => ({ seed: { id: seed, name: seed }, picks: ids.map((id) => ({ id, name: id, year: 2020, score: 1, because: [seed], link: 'director X' })) })
	const picks = {
		profiles: {
			sam: {
				movie: [],
				series: [],
				because: { movie: [favorite('Heat', ['tt11', 'tt12']), favorite('Alien', ['tt13'])], series: [favorite('Lost', ['tt14'])] }
			}
		}
	}
	const day = (date) => engine.metasFor('graph-because-movie-profile-sam', picks, date)
	const today = day(new Date(2026, 10, 1, 12))
	assert.deepEqual(day(new Date(2026, 10, 1, 23)), today)
	assert.equal(today[0].type, 'movie')
	assert.match(today[0].description, /^Because you liked (Heat|Alien) \(director X\)\.$/)
	// Two favorites alternate from day to day.
	assert.notDeepEqual(day(new Date(2026, 10, 2, 12)).map((meta) => meta.id), today.map((meta) => meta.id))
	assert.deepEqual(engine.metasFor('graph-because-series-profile-sam', picks).map((meta) => [meta.id, meta.type]), [['tt14', 'series']])
	assert.deepEqual(engine.metasFor('graph-because-movie-profile-alex-q', PICKS), [])
	assert.deepEqual(engine.metasFor('graph-because-movie-household', PICKS), [])
})

test('metasFor serves the selected genre row, or [] for a genre without picks', () => {
	const genrePick = (id, name) => ({ id, name, year: 2020, score: 1, because: ['Seed'], link: 'director X' })
	const picks = {
		profiles: {
			sam: {
				movie: [{ id: 'tt1', name: 'Base', year: 2001, score: 1, because: ['Seed'] }],
				series: [],
				dropin: [],
				byGenre: {
					Comedy: { movie: [genrePick('tt21', 'Funny')], series: [], dropin: [] },
					Drama: { movie: [genrePick('tt22', 'Serious'), genrePick('tt23', 'Solemn')], series: [], dropin: [] }
				}
			}
		}
	}
	const now = new Date(2026, 10, 1, 12)
	const idsFor = (extra, id = 'graph-movie-profile-sam') => engine.metasFor(id, picks, now, undefined, extra).map((meta) => meta.id)

	const [comedy] = engine.metasFor('graph-movie-profile-sam', picks, now, undefined, { genre: 'Comedy' })
	assert.equal(comedy.id, 'tt21')
	assert.equal(comedy.poster, 'https://images.metahub.space/poster/medium/tt21/img')
	assert.equal(comedy.description, 'Because you liked Seed (director X).')
	assert.deepEqual(new Set(idsFor({ genre: ['Drama'] })), new Set(['tt22', 'tt23']))
	assert.deepEqual(idsFor(), ['tt1'])
	assert.deepEqual(idsFor({ genre: '' }), ['tt1'])
	assert.deepEqual(idsFor({ genre: [] }), ['tt1'])
	assert.deepEqual(idsFor({ genre: 'Unknown' }), [])
	assert.deepEqual(idsFor({ genre: 'Western' }), [])
	assert.deepEqual(idsFor({ genre: 'Comedy' }, 'graph-series-profile-sam'), [])
})

test('each genre rotates independently with its own row key', () => {
	const items = Array.from({ length: 8 }, (_, ii) => ({ id: `tt${ii + 1}`, name: `T${ii + 1}`, year: 2020, score: 1, because: [] }))
	const rows = { movie: items, series: [], dropin: [] }
	const picks = { profiles: { sam: { ...rows, byGenre: { Comedy: rows, Drama: rows } } } }
	const now = new Date(2026, 10, 1, 12)
	const idsFor = (extra) => engine.metasFor('graph-movie-profile-sam', picks, now, undefined, extra).map((meta) => meta.id)
	const rotated = (rowKey) => rotateDaily(items, rowKey, now).map((pick) => pick.id)

	assert.deepEqual(idsFor(), rotated('graph-movie-profile-sam'))
	assert.deepEqual(idsFor({ genre: 'Comedy' }), rotated('graph-movie-profile-sam:Comedy'))
	assert.deepEqual(idsFor({ genre: 'Drama' }), rotated('graph-movie-profile-sam:Drama'))
	assert.notDeepEqual(idsFor({ genre: 'Comedy' }), idsFor({ genre: 'Drama' }))
})

test('metasFor serves the household and handles missing data', () => {
	assert.deepEqual(engine.metasFor('graph-movie-household', PICKS).map((meta) => meta.id), ['tt3'])
	assert.deepEqual(engine.metasFor('graph-movie-household', { profiles: PICKS.profiles }), [])
	assert.deepEqual(engine.metasFor('graph-movie-profile-nobody', PICKS), [])
	assert.deepEqual(engine.metasFor('graph-movie-profile-alex-q', null), [])
	assert.equal(engine.metasFor('dashboard-movies', PICKS), null)
})

test('refreshPicks writes the watched list and runs the engine catalog command', async () => {
	const calls = []
	const exec = async (command, args, options) => {
		calls.push({ command, args, options })
		fs.writeFileSync(path.join(cacheDir, engine.PICKS_FILE), JSON.stringify(PICKS))
	}
	const picks = await engine.refreshPicks({ libraryItems: [watchedItem('tt9', { timesWatched: 2 })], exec, log: () => {} })

	assert.deepEqual(picks, PICKS)
	assert.deepEqual(JSON.parse(fs.readFileSync(path.join(cacheDir, 'engine-exclude.json'), 'utf8')), ['tt9'])
	assert.equal(JSON.parse(fs.readFileSync(path.join(cacheDir, engine.HISTORY_FILE), 'utf8'))[0].id, 'tt9')
	const [{ command, args, options }] = calls
	assert.ok(args.includes('--history'))
	assert.ok(args.includes('--format-labels'))
	assert.equal(command, 'uv')
	assert.deepEqual(args.slice(2, 5), ['run', 'engine', 'catalog'])
	assert.equal(args[args.indexOf('--ratings') + 1], path.join(cacheDir, 'ratings.json'))
	assert.ok(options.timeout > 0)
})

test('refreshPicks passes engine failures to the caller', async () => {
	const exec = async () => { throw new Error('uv: command not found') }
	await assert.rejects(engine.refreshPicks({ libraryItems: [], exec, log: () => {} }), /uv: command not found/)
})

test('metasFor leads the description with content warnings', () => {
	const picks = { profiles: { sam: { movie: [{ id: 'tt10', name: 'Ten', year: 2010, score: 1, because: ['Seed'], vibes: ['grim'], keywords: ['rape and revenge'] }], series: [] } } }
	assert.equal(
		engine.metasFor('graph-movie-profile-sam', picks)[0].description,
		'Warning: rape (TMDB keyword: rape and revenge). Because you liked Seed. Vibe: grim.'
	)
})

test('metasFor names the warning level, applies cached DDD votes, and serves an emblem poster during a request', () => {
	const pick = (id) => ({ id, name: id, year: 2010, score: 1, because: [], vibes: [], keywords: ['sexual abuse'] })
	const picks = { profiles: { sam: { movie: [pick('tt11'), pick('tt12')], series: [] } } }
	fs.mkdirSync(path.join(cacheDir, 'ddd'), { recursive: true })
	fs.writeFileSync(path.join(cacheDir, 'ddd', 'tt12.json'), JSON.stringify({
		imdb_id: 'tt12', ddd_id: 5, fetched_at: new Date().toISOString(), topics: { 182: { yes: 9, no: 0, severity: { Explicit: 6 } } }
	}))
	let metas
	trackOrigin({ protocol: 'http', get: () => '192.168.1.162:7070' }, {}, () => {
		metas = Object.fromEntries(engine.metasFor('graph-movie-profile-sam', picks).map((meta) => [meta.id, meta]))
	})
	assert.equal(metas.tt11.description, 'Warning: sexual assault (TMDB keyword: sexual abuse).')
	assert.equal(metas.tt11.poster, 'http://192.168.1.162:7070/poster/sexual_assault/tt11.jpg')
	assert.equal(metas.tt12.description, 'Warning: sexual assault (9 of 9 DDD voters; severity votes: explicit 6).')
	assert.equal(metas.tt12.poster, 'http://192.168.1.162:7070/poster/sexual_assault/tt12.jpg')
})

test('withKeywords adds the engine keyword matches to cards by IMDb id', () => {
	const picks = { profiles: {}, keywords: { tt1: ['rape'] } }
	const cards = [{ id: 'tt1', name: 'Flagged' }, { id: 'tt2', name: 'Clean' }]
	assert.deepEqual(engine.withKeywords(cards, picks), [
		{ id: 'tt1', name: 'Flagged', keywords: ['rape'] },
		{ id: 'tt2', name: 'Clean', keywords: [] }
	])
	assert.deepEqual(engine.withKeywords(cards, null).map((card) => card.keywords), [[], []])
})
