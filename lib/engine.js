const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')
const { isRecentlyWatched } = require('./history')
const { rotateDaily, pickDaily } = require('./rotation')
const { resolveWarnings } = require('./warningSources')
const { posterUrl } = require('./poster')
const { warningLine } = require('./contentWarnings')

const ENGINE_DIR = path.join(__dirname, '..', 'engine')
const PICKS_FILE = 'engine-picks.json'
const EXCLUDE_FILE = 'engine-exclude.json'
const HISTORY_FILE = 'engine-history.json'
const FORMAT_LABELS_FILE = 'format-labels.json'
const PICKS_PER_KIND = Number(process.env.ENGINE_PICKS_PER_KIND) || 50
const HOUSEHOLD = 'household'
// The graph load and scoring take about 5 s per run; this limit catches a hung process.
const TIMEOUT_MS = 5 * 60 * 1000

// Everything ever played counts as watched, not only the recent history window.
function watchedItems(libraryItems) {
	return libraryItems.filter((item) => item._id?.startsWith('tt') && isRecentlyWatched(item, 0))
}

function watchedIds(libraryItems) {
	return watchedItems(libraryItems).map((item) => item._id)
}

// How far each watched title got, for the engine's completion signal: the
// share of a movie's runtime that was watched, or the episodes played of a
// show, plus the minutes watched in total.
function watchedHistory(libraryItems) {
	return watchedItems(libraryItems).map((item) => {
		const state = item.state || {}
		const minutes = Math.round((state.overallTimeWatched || 0) / 60000)
		return item.type === 'movie'
			? { id: item._id, type: 'movie', minutes, fraction: state.duration > 0 ? Math.min((state.overallTimeWatched || 0) / state.duration, 1.2) : null }
			: { id: item._id, type: 'series', minutes, episodes: state.timesWatched || 0 }
	})
}

// Writes .cache/engine-picks.json: { profiles: { [name]: { movie, series, ... } }, household?, keywords }.
async function refreshPicks({ libraryItems, exec = promisify(execFile), log = console.log }) {
	const watched = watchedIds(libraryItems)
	cache.write(EXCLUDE_FILE, watched)
	cache.write(HISTORY_FILE, watchedHistory(libraryItems))
	await exec(
		'uv',
		[
			'--directory', ENGINE_DIR,
			'run', 'engine', 'catalog',
			'--ratings', path.join(cache.CACHE_DIR, 'ratings.json'),
			'--exclude', path.join(cache.CACHE_DIR, EXCLUDE_FILE),
			'--history', path.join(cache.CACHE_DIR, HISTORY_FILE),
			'--format-labels', path.join(cache.CACHE_DIR, FORMAT_LABELS_FILE),
			'--output', path.join(cache.CACHE_DIR, PICKS_FILE),
			'--count', String(PICKS_PER_KIND)
		],
		{ timeout: TIMEOUT_MS }
	)
	log(`engine picks refreshed (${watched.length} watched titles left out)`)
	return cache.read(PICKS_FILE)
}

function slug(name) {
	return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
}

// The engine rows: movies, in-order series, and drop-in series (watch any episode).
const ROWS = [
	{ row: 'movie', type: 'movie', title: 'Picks' },
	{ row: 'series', type: 'series', title: 'Picks' },
	{ row: 'dropin', type: 'series', title: 'Drop-in picks' }
]

// Per profile only: titles like one favorite of that profile, a different favorite each day.
const BECAUSE_ROWS = [
	{ row: 'because-movie', type: 'movie' },
	{ row: 'because-series', type: 'series' }
]

// One catalog per profile and row, plus household catalogs when there are two
// or more profiles. The "Because ... liked" rows come last.
function catalogsFor(profiles) {
	const owners = profiles.length > 1 ? [...profiles, HOUSEHOLD] : profiles
	const engineRows = owners.flatMap((owner) =>
		ROWS.map(({ row, type, title }) => ({
			type,
			id: `graph-${row}-${owner === HOUSEHOLD ? HOUSEHOLD : `profile-${slug(owner)}`}`,
			name: owner === HOUSEHOLD ? `${title} for the household` : `${title} for ${owner}`
		}))
	)
	const becauseRows = profiles.flatMap((owner) =>
		BECAUSE_ROWS.map(({ row, type }) => ({ type, id: `graph-${row}-profile-${slug(owner)}`, name: `Because ${owner} liked` }))
	)
	return [...engineRows, ...becauseRows]
}

// The first seed carries its link, as in "The Witch (director Robert Eggers)".
// With `becauseWanted` the seeds are want-list titles, which the profile has not seen.
function becauseList(pick) {
	const [first, ...rest] = pick.because
	return [pick.link ? `${first} (${pick.link})` : first, ...rest].join(', ')
}

// A flagged title gets a poster with the warning emblem (poster.js) and a first
// description line such as "Warning: rape or explicit sexual assault (11 of 12 DDD voters)."
// The newest cached sources apply at once, before the next engine rebuild.
function toMeta(type, pick, settings) {
	const warnings = resolveWarnings(pick.id, pick.keywords, settings)
	return {
		id: pick.id,
		type,
		name: pick.name,
		poster: posterUrl(pick.id, warnings),
		releaseInfo: pick.year ? String(pick.year) : undefined,
		description: [
			...warnings.map(warningLine),
			pick.because.length ? `Because you ${pick.becauseWanted ? 'want to watch' : 'liked'} ${becauseList(pick)}.` : '',
			pick.vibes?.length ? `Vibe: ${pick.vibes.join(', ')}.` : ''
		].filter(Boolean).join(' ') || undefined
	}
}

// Adds the engine's TMDB keyword matches to cards from outside the picks, such
// as the /rate deck, for `withWarningSources()`. A title outside the engine's
// pool, or a missing picks file, gives none.
function withKeywords(cards, picks) {
	return cards.map((card) => ({ ...card, keywords: picks?.keywords?.[card.id] || [] }))
}

// Returns null when `catalogId` is not an engine catalog. `settings` are the
// Stremio settings for the warnings (addonConfig.js); the defaults otherwise. An engine row
// rotates daily; a "Because ... liked" row shows one favorite per day (see rotation.js).
function metasFor(catalogId, picks, now = new Date(), settings = undefined) {
	const match = /^graph-(movie|series|dropin|because-movie|because-series)-(.+)$/.exec(catalogId)
	if (!match) return null
	const [, row, owner] = match
	const { type } = [...ROWS, ...BECAUSE_ROWS].find((entry) => entry.row === row)
	if (!picks) return []

	let lists
	if (owner === HOUSEHOLD) lists = picks.household
	else {
		const name = Object.keys(picks.profiles).find((profile) => `profile-${slug(profile)}` === owner)
		lists = name && picks.profiles[name]
	}
	if (row.startsWith('because-')) {
		const favorite = pickDaily(lists?.because?.[type] || [], catalogId, now)
		return (favorite?.picks || []).map((pick) => toMeta(type, pick, settings))
	}
	return rotateDaily(lists?.[row] || [], catalogId, now).map((pick) => toMeta(type, pick, settings))
}

module.exports = { refreshPicks, watchedIds, watchedHistory, catalogsFor, metasFor, withKeywords, PICKS_FILE, HISTORY_FILE }
