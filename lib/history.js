const { isRecentlyWatched } = require('./recommend')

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

module.exports = { pendingHistory }
