const tmdb = require('./tmdb')
const { MOVIE_GENRES, TV_GENRES, MOVIE_GENRE_NAMES, TV_GENRE_NAMES } = require('./genres')
const { weightForRating } = require('./ratings')

const STREMIO_TO_TMDB_TYPE = { movie: 'movie', series: 'tv' }
const TMDB_TO_STREMIO_TYPE = { movie: 'movie', tv: 'series' }
const GENRE_MAPS = { movie: MOVIE_GENRES, tv: TV_GENRES }
const GENRE_NAMES_BY_TYPE = { movie: MOVIE_GENRE_NAMES, tv: TV_GENRE_NAMES }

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

function entryGenres(entry) {
	const genreMap = GENRE_MAPS[entry.tmdbType]
	return (entry.candidate.genre_ids || []).map((id) => genreMap[id]).filter(Boolean)
}

// Greedily walks the ranked list once, keeping an entry as soon as it still
// helps some genre reach `minPerGenre`, then tops up with the next
// highest-ranked leftovers (regardless of genre) up to `maxTotal`.
function selectWithGenreCoverage(ranked, genreNames, minPerGenre, maxTotal) {
	const selected = new Map()
	const perGenreCount = new Map(genreNames.map((g) => [g, 0]))

	for (const entry of ranked) {
		const genres = entryGenres(entry)
		const stillNeeded = genres.some((g) => (perGenreCount.get(g) || 0) < minPerGenre)
		if (!stillNeeded) continue

		const key = `${entry.tmdbType}:${entry.tmdbId}`
		selected.set(key, entry)
		for (const g of genres) perGenreCount.set(g, (perGenreCount.get(g) || 0) + 1)
	}

	for (const entry of ranked) {
		if (selected.size >= maxTotal) break
		selected.set(`${entry.tmdbType}:${entry.tmdbId}`, entry)
	}

	const shortGenres = genreNames.filter((g) => (perGenreCount.get(g) || 0) < minPerGenre)
	return { selected: Array.from(selected.values()), shortGenres }
}

function toMeta(tmdbType, imdbId, candidate) {
	const genreMap = GENRE_MAPS[tmdbType]
	const genres = (candidate.genre_ids || []).map((id) => genreMap[id]).filter(Boolean)

	return {
		id: imdbId,
		type: TMDB_TO_STREMIO_TYPE[tmdbType],
		name: candidate.title || candidate.name,
		genres: genres.length ? genres : undefined,
		poster: candidate.poster_path ? `https://image.tmdb.org/t/p/w342${candidate.poster_path}` : undefined,
		description: candidate.overview || undefined,
		releaseInfo: (candidate.release_date || candidate.first_air_date || '').slice(0, 4) || undefined
	}
}

async function buildRecommendations({
	libraryItems,
	tmdbApiKey,
	historyDays = 365,
	minPerGenre = 10,
	maxPerType = 150,
	ratings = {},
	log = () => {}
}) {
	const since = Date.now() - historyDays * 24 * 60 * 60 * 1000
	const watched = libraryItems.filter((item) => isRecentlyWatched(item, since))
	log(`${watched.length} of ${libraryItems.length} library items were watched in the last ${historyDays} days`)

	const tmdbClient = tmdb.client(tmdbApiKey)
	const watchedTmdbKeys = new Set()
	// key: "movie:123" -> { count, tmdbType, tmdbId, candidate }
	const scores = new Map()

	for (const item of watched) {
		// Only IMDb-keyed items (the common case for Cinemeta-sourced content) map onto TMDB.
		if (!item._id || !item._id.startsWith('tt')) {
			log(`skipping non-IMDb library id: ${item._id}`)
			continue
		}

		const tmdbType = STREMIO_TO_TMDB_TYPE[item.type]

		let found
		try {
			found = await tmdbClient.findByImdbId(item._id)
		} catch (err) {
			log(`TMDB find failed for ${item._id}: ${err.message}`)
			continue
		}

		const match = (tmdbType === 'movie' ? found.movie_results : found.tv_results)?.[0]
		if (!match) continue

		watchedTmdbKeys.add(`${tmdbType}:${match.id}`)

		// A disliked title (weight 0) still counts as "watched" (excluded from
		// output above) but shouldn't generate any recommendations of its own.
		const weight = weightForRating(ratings[item._id]?.rating)
		if (weight === 0) continue

		let related
		try {
			related = await tmdbClient.recommendations(tmdbType, match.id)
			if (!related.results?.length) related = await tmdbClient.similar(tmdbType, match.id)
		} catch (err) {
			log(`TMDB recommendations failed for ${tmdbType}/${match.id}: ${err.message}`)
			continue
		}

		for (const candidate of related.results || []) {
			const key = `${tmdbType}:${candidate.id}`
			const existing = scores.get(key)
			if (existing) existing.count += weight
			else scores.set(key, { count: weight, tmdbType, tmdbId: candidate.id, candidate })
		}
	}

	for (const key of watchedTmdbKeys) scores.delete(key)

	const rank = (a, b) => b.count - a.count || (b.candidate.popularity || 0) - (a.candidate.popularity || 0)
	const allEntries = Array.from(scores.values())

	let selected = []
	for (const tmdbType of ['movie', 'tv']) {
		const ranked = allEntries.filter((e) => e.tmdbType === tmdbType).sort(rank)
		const { selected: typeSelected, shortGenres } = selectWithGenreCoverage(
			ranked,
			GENRE_NAMES_BY_TYPE[tmdbType],
			minPerGenre,
			maxPerType
		)
		if (shortGenres.length) {
			log(`${tmdbType}: fewer than ${minPerGenre} recommendations for: ${shortGenres.join(', ')}`)
		}
		selected = selected.concat(typeSelected)
	}

	const metas = []
	for (const entry of selected) {
		let imdbId
		try {
			const ext = await tmdbClient.externalIds(entry.tmdbType, entry.tmdbId)
			imdbId = ext.imdb_id
		} catch (err) {
			log(`TMDB external_ids failed for ${entry.tmdbType}/${entry.tmdbId}: ${err.message}`)
		}
		if (!imdbId) continue

		metas.push(toMeta(entry.tmdbType, imdbId, entry.candidate))
	}

	// external_ids failures can drop a genre below the guarantee made during
	// selection above, so log the count actually delivered, post-resolution.
	// Deliberately not backfilled with unrelated titles — a short genre here
	// just means this user's history doesn't have much pulling that direction.
	for (const tmdbType of ['movie', 'tv']) {
		const stremioType = TMDB_TO_STREMIO_TYPE[tmdbType]
		const ofType = metas.filter((m) => m.type === stremioType)
		for (const genre of GENRE_NAMES_BY_TYPE[tmdbType]) {
			const count = ofType.filter((m) => (m.genres || []).includes(genre)).length
			if (count < minPerGenre) log(`${stremioType}: only ${count}/${minPerGenre} final recommendations for genre "${genre}"`)
		}
	}

	return metas
}

module.exports = { buildRecommendations, isRecentlyWatched }
