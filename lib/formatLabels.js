const cache = require('./cache')
const ratings = require('./ratings')
const { isRecentlyWatched } = require('./history')
const { FILES, SEEN_VERDICTS } = require('./constants')

const FILE = FILES.FORMAT_LABELS
// "unsure" is kept so the deck does not ask again, but the engine ignores it.
const FORMATS = ['drop_in', 'in_order', 'unsure']
// With about this many drop-in and in-order labels, a fitted model can be compared with the rule.
const LABEL_TARGET = 60
// The ids sent per live-engine /series call, so a large history is not one huge request.
const SERIES_BATCH = 100

// Shape: { [imdbId]: { format, by, labeledAt } }. One label per show for the whole household.
function read() {
	return cache.read(FILE) || {}
}

// Validates a label from an API request body. Returns { format } or { error }; format null clears.
function parseLabel(body) {
	const { format } = body
	if (format === null) return { format: null }
	if (!FORMATS.includes(format)) return { error: `format must be one of ${FORMATS.join(', ')}, or null` }
	return { format }
}

function saveLabel(imdbId, format, profile) {
	const labels = read()
	if (format == null) delete labels[imdbId]
	else labels[imdbId] = { format, by: profile, labeledAt: new Date().toISOString() }
	cache.write(FILE, labels)
	return labels[imdbId] || null
}

function progress(labels = read()) {
	const done = Object.values(labels).filter((label) => label.format !== 'unsure').length
	return { done, target: LABEL_TARGET }
}

// Titles the household knows: the Stremio history (newest first), then titles
// that any profile rated or gave a seen verdict. The engine keeps only series.
function knownIds(libraryItems) {
	const watched = libraryItems
		.filter((item) => item.type === 'series' && item._id?.startsWith('tt') && isRecentlyWatched(item, 0))
		.sort((left, right) => new Date(right.state.lastWatched) - new Date(left.state.lastWatched))
		.map((item) => item._id)
	const seen = ratings.listProfiles().flatMap((profile) =>
		Object.entries(ratings.forProfile(profile))
			.filter(([, judgement]) => judgement.rating != null || SEEN_VERDICTS.has(judgement.verdict))
			.map(([id]) => id)
	)
	return [...new Set([...watched, ...seen])]
}

// The next unlabelled shows for the deck. `seriesInfo(ids)` gives { id, name, year }
// for the ids that are series, in the given order.
async function labelQueue({ libraryItems, seriesInfo, count = 20, batchSize = SERIES_BATCH }) {
	const labels = read()
	const ids = knownIds(libraryItems).filter((id) => !labels[id])
	const shows = []
	for (let start = 0; start < ids.length && shows.length < count; start += batchSize) {
		shows.push(...await seriesInfo(ids.slice(start, start + batchSize)))
	}
	return {
		cards: shows.slice(0, count).map((show) => ({
			...show,
			type: 'series',
			poster: `https://images.metahub.space/poster/medium/${show.id}/img`
		})),
		progress: progress(labels)
	}
}

module.exports = { FILE, FORMATS, LABEL_TARGET, SERIES_BATCH, parseLabel, saveLabel, labelQueue }
