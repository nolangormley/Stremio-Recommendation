const { execFileGroup } = require('./process')
const cache = require('./cache')
const { isRecentlyWatched } = require('./history')
const { rotateDaily, pickDaily } = require('./rotation')
const { resolveWarnings } = require('./warningSources')
const { posterUrl } = require('./poster')
const { warningLine } = require('./contentWarnings')
const { FILES, engineArgs, cachePath } = require('./constants')
const { read: readOverrides } = require('./warningOverrides')
const GENRE_OPTIONS = require('../engine/src/engine/genre_options.json')

const PICKS_FILE = FILES.PICKS
const EXCLUDE_FILE = FILES.EXCLUDE
const HISTORY_FILE = FILES.HISTORY
const FORMAT_LABELS_FILE = FILES.FORMAT_LABELS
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
async function refreshPicks({ libraryItems, exec = execFileGroup, log = console.log }) {
	const watched = watchedIds(libraryItems)
	cache.write(EXCLUDE_FILE, watched)
	cache.write(HISTORY_FILE, watchedHistory(libraryItems))
	await exec(
		'uv',
		engineArgs(
			'catalog',
			'--ratings', cachePath(FILES.RATINGS),
			'--exclude', cachePath(EXCLUDE_FILE),
			'--history', cachePath(HISTORY_FILE),
			'--format-labels', cachePath(FORMAT_LABELS_FILE),
			'--output', cachePath(PICKS_FILE),
			'--count', String(PICKS_PER_KIND)
		),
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
// or more profiles. The "Because ... liked" rows come last. The Picks rows
// offer a genre filter for Stremio's genre split.
function catalogsFor(profiles) {
	const owners = profiles.length > 1 ? [...profiles, HOUSEHOLD] : profiles
	const engineRows = owners.flatMap((owner) =>
		ROWS.map(({ row, type, title }) => ({
			type,
			id: `graph-${row}-${owner === HOUSEHOLD ? HOUSEHOLD : `profile-${slug(owner)}`}`,
			name: owner === HOUSEHOLD ? `${title} for the household` : `${title} for ${owner}`,
			extra: [{ name: 'genre', options: GENRE_OPTIONS, isRequired: false }]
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
function toMeta(type, pick, settings, overrides) {
	const warnings = resolveWarnings(pick.id, pick.keywords, settings, overrides)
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

function requestedGenre(extra) {
	const value = Array.isArray(extra?.genre) ? extra.genre.find((item) => typeof item === 'string') : extra?.genre
	return typeof value === 'string' ? value.trim() : ''
}

// Returns null when `catalogId` is not an engine catalog. `settings` are the
// Stremio settings for the warnings (addonConfig.js); the defaults otherwise.
// `extra.genre` selects a precomputed genre row of the Picks rows. An engine row
// rotates daily, with its own rotation for each genre; a "Because ... liked"
// row shows one favorite per day (see rotation.js).
function metasFor(catalogId, picks, now = new Date(), settings = undefined, extra = undefined) {
	const match = /^graph-(movie|series|dropin|because-movie|because-series)-(.+)$/.exec(catalogId)
	if (!match) return null
	const [, row, owner] = match
	const { type } = [...ROWS, ...BECAUSE_ROWS].find((entry) => entry.row === row)
	if (!picks) return []
	const overrides = readOverrides()

	let lists
	if (owner === HOUSEHOLD) lists = picks.household
	else {
		const name = Object.keys(picks.profiles).find((profile) => `profile-${slug(profile)}` === owner)
		lists = name && picks.profiles[name]
	}
	if (row.startsWith('because-')) {
		const favorite = pickDaily(lists?.because?.[type] || [], catalogId, now)
		return (favorite?.picks || []).map((pick) => toMeta(type, pick, settings, overrides))
	}
	const genre = requestedGenre(extra)
	if (genre && !GENRE_OPTIONS.includes(genre)) return []
	const items = genre ? lists?.byGenre?.[genre]?.[row] || [] : lists?.[row] || []
	const rowKey = genre ? `${catalogId}:${genre}` : catalogId
	return rotateDaily(items, rowKey, now).map((pick) => toMeta(type, pick, settings, overrides))
}

module.exports = {
	refreshPicks,
	watchedIds,
	watchedHistory,
	catalogsFor,
	metasFor,
	withKeywords,
	GENRE_OPTIONS,
	PICKS_FILE,
	HISTORY_FILE
}
