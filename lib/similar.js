const { liveRequest } = require('./live')
const { withDetails } = require('./details')
const { resolveWarnings } = require('./warningSources')
const { posterUrl } = require('./poster')
const { warningLine } = require('./contentWarnings')

const DEFAULT_COUNT = 12
const MAX_COUNT = 20
const SEARCH_COUNT = 20
const MAX_ID_LENGTH = 32

// Stremio cannot add a row to a title page that Cinemeta serves (the first
// addon with a meta for the id wins, and Cinemeta is first), so the addon
// offers "More like ..." as search catalogs instead: searching a title name
// shows the titles like the best match. A required `search` extra keeps them
// off the Board and Discover.
const SEARCH_CATALOGS = ['movie', 'series'].map((type) => ({
	type,
	id: `similar-${type}`,
	name: 'More like this',
	extra: [{ name: 'search', isRequired: true }]
}))

function poster(id) {
	return `https://images.metahub.space/poster/medium/${id}/img`
}

function withPoster(card) {
	return { ...card, type: card.kind, poster: poster(card.id) }
}

// Validates the /api/similar query: { id, members, count } or { error }.
// `members` is a comma-separated list of profiles; it may be empty.
function parseSimilarQuery(query, profiles) {
	const id = typeof query.id === 'string' ? query.id.trim() : ''
	if (!id || id.length > MAX_ID_LENGTH) return { error: 'missing id' }
	const members = typeof query.members === 'string' && query.members ? query.members.split(',') : []
	const unknown = members.filter((member) => !profiles.includes(member))
	if (unknown.length) return { error: `unknown profile: ${unknown.join(', ')}` }
	const count = Math.min(Math.max(Number.parseInt(query.count, 10) || DEFAULT_COUNT, 1), MAX_COUNT)
	return { id, members, count }
}

// The title with its TMDB overview and links, and the titles like it, with posters.
// `title` is null when the id is not in the engine's pool.
async function similarTitles({ id, members, count, tmdbClient }) {
	const { title, similar } = await liveRequest('/similar', { id, members, count })
	if (!title) return { title: null, similar: [] }
	const [detailed] = await withDetails([withPoster(title)], tmdbClient)
	return { title: detailed, similar: similar.map(withPoster) }
}

// Flagged titles get the emblem poster and a warning line, as in the engine rows (engine.js).
function toMeta(title, card, settings) {
	const warnings = resolveWarnings(card.id, card.keywords, settings)
	return {
		id: card.id,
		type: card.kind,
		name: card.name,
		poster: posterUrl(card.id, warnings),
		releaseInfo: card.year ? String(card.year) : undefined,
		description: [
			...warnings.map(warningLine),
			`Like ${title.name}${title.year ? ` (${title.year})` : ''}${card.link ? `: ${card.link}` : ''}.`
		].join(' ')
	}
}

// The metas for a "More like this" search catalog, or null when `catalogId` is not one.
// `settings` are the Stremio settings for the warnings (addonConfig.js); the defaults otherwise.
async function searchMetas(catalogId, extra, settings = undefined) {
	const catalog = SEARCH_CATALOGS.find((entry) => entry.id === catalogId)
	if (!catalog) return null
	const query = extra?.search?.trim()
	if (!query) return []
	const { title, similar } = await liveRequest('/similar', { query, kind: catalog.type, count: SEARCH_COUNT })
	return title ? similar.map((card) => toMeta(title, card, settings)) : []
}

module.exports = { SEARCH_CATALOGS, parseSimilarQuery, similarTitles, searchMetas }
