// Stremio only sets state.lastWatched when something was actually played, so
// "watched in the last year" = played recently, with a light sanity check
// (timesWatched/flaggedWatched/timeWatched) to filter out one-second misclicks.
// `removed` is ignored: a title played without being added to the library
// is stored as removed (and temp), but it was still watched.
function isRecentlyWatched(item, sinceMs) {
	if (item.type !== 'movie' && item.type !== 'series') return false

	const state = item.state || {}
	if (!state.lastWatched) return false

	const lastWatched = new Date(state.lastWatched).getTime()
	if (Number.isNaN(lastWatched) || lastWatched < sinceMs) return false

	return state.timesWatched >= 1 || state.flaggedWatched >= 1 || state.timeWatched > 60_000
}

// Watched titles that a profile still has to rate, newest first. All
// profiles share one Stremio history, so only the given profile's ratings
// and dismissals hide a title; another profile's judgements do not.
function pendingHistory(libraryItems, judgements, sinceMs) {
	return libraryItems
		.filter((item) => isRecentlyWatched(item, sinceMs))
		.filter((item) => {
			const judgement = judgements[item._id]
			return !(judgement && (judgement.rating != null || judgement.dismissed))
		})
		.sort((a, b) => new Date(b.state.lastWatched) - new Date(a.state.lastWatched))
		.map((item) => ({
			id: item._id,
			name: item.name,
			type: item.type,
			poster: item.poster,
			lastWatched: item.state.lastWatched
		}))
}

module.exports = { pendingHistory, isRecentlyWatched }
