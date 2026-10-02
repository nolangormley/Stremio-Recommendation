const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')
const { isRecentlyWatched } = require('./recommend')

const ENGINE_DIR = path.join(__dirname, '..', 'engine')
const PICKS_FILE = 'engine-picks.json'
const EXCLUDE_FILE = 'engine-exclude.json'
const PICKS_PER_KIND = Number(process.env.ENGINE_PICKS_PER_KIND) || 50
const HOUSEHOLD = 'household'
// The graph load and scoring take about 5 s per run; this limit catches a hung process.
const TIMEOUT_MS = 5 * 60 * 1000

// Everything ever played counts as watched, not only the recent history window.
function watchedIds(libraryItems) {
	return libraryItems.filter((item) => item._id?.startsWith('tt') && isRecentlyWatched(item, 0)).map((item) => item._id)
}

// Writes .cache/engine-picks.json: { profiles: { [name]: { movie, series } }, household? }.
async function refreshPicks({ libraryItems, exec = promisify(execFile), log = console.log }) {
	const watched = watchedIds(libraryItems)
	cache.write(EXCLUDE_FILE, watched)
	await exec(
		'uv',
		[
			'--directory', ENGINE_DIR,
			'run', 'engine', 'catalog',
			'--ratings', path.join(cache.CACHE_DIR, 'ratings.json'),
			'--exclude', path.join(cache.CACHE_DIR, EXCLUDE_FILE),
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

// One catalog per profile and kind, plus a household catalog when there are two or more profiles.
function catalogsFor(profiles) {
	const owners = profiles.length > 1 ? [...profiles, HOUSEHOLD] : profiles
	return owners.flatMap((owner) =>
		['movie', 'series'].map((type) => ({
			type,
			id: `graph-${type}-${owner === HOUSEHOLD ? HOUSEHOLD : `profile-${slug(owner)}`}`,
			name: owner === HOUSEHOLD ? 'Picks for the household' : `Picks for ${owner}`
		}))
	)
}

function toMeta(type, pick) {
	return {
		id: pick.id,
		type,
		name: pick.name,
		poster: `https://images.metahub.space/poster/medium/${pick.id}/img`,
		releaseInfo: pick.year ? String(pick.year) : undefined,
		description: pick.because.length ? `Because you liked ${pick.because.join(', ')}.` : undefined
	}
}

// Returns null when `catalogId` is not an engine catalog.
function metasFor(catalogId, picks) {
	const match = /^graph-(movie|series)-(.+)$/.exec(catalogId)
	if (!match) return null
	const [, type, owner] = match
	if (!picks) return []

	let lists
	if (owner === HOUSEHOLD) lists = picks.household
	else {
		const name = Object.keys(picks.profiles).find((profile) => `profile-${slug(profile)}` === owner)
		lists = name && picks.profiles[name]
	}
	return (lists?.[type] || []).map((pick) => toMeta(type, pick))
}

module.exports = { refreshPicks, watchedIds, catalogsFor, metasFor, PICKS_FILE }
