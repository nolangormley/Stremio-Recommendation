// Genre chips on /live: the common genres first, the rest behind a "More genres" chip.

const COMMON_GENRES = ['Comedy', 'Drama', 'Thriller', 'Horror', 'Action', 'Crime', 'Sci-Fi', 'Romance', 'Mystery', 'Animation', 'Documentary', 'Fantasy']

// A selected rare genre always shows, so a saved filter is never hidden.
function visibleGenres(genres, selected, expanded) {
	const common = COMMON_GENRES.filter((genre) => genres.includes(genre))
	const rare = genres.filter((genre) => !COMMON_GENRES.includes(genre))
	const shownRare = rare.filter((genre) => expanded || selected.has(genre))
	return { shown: [...common, ...shownRare], hidden: rare.length - shownRare.length, hasMore: rare.length > 0 }
}

if (typeof module !== 'undefined') module.exports = { COMMON_GENRES, visibleGenres }
