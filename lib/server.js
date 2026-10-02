const path = require('path')
const express = require('express')
const { getRouter } = require('stremio-addon-sdk')
const stremioApi = require('./stremioApi')
const tmdb = require('./tmdb')
const deck = require('./deck')
const { getAuthKey, refresh } = require('./refresh')
const { isRecentlyWatched } = require('./recommend')
const ratings = require('./ratings')
const cache = require('./cache')

const DECK_BATCH = 20
const MAX_DECK_COUNT = 500

function requireProfile(req, res) {
	const profile = req.query.profile ?? req.body?.profile
	if (!ratings.listProfiles().includes(profile)) {
		res.status(400).json({ error: `unknown profile: ${profile}` })
		return null
	}
	return profile
}

function createServer(addonInterface) {
	const app = express()
	app.use(express.json())

	app.use(getRouter(addonInterface))
	app.use(express.static(path.join(__dirname, '..', 'public')))
	app.get('/rate', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'rate.html')))

	app.get('/api/profiles', (req, res) => res.json(ratings.listProfiles()))

	app.post('/api/profiles', (req, res) => {
		const { name } = req.body || {}
		if (!ratings.isValidProfileName(name)) {
			return res.status(400).json({ error: 'name must be 1-24 letters, digits, spaces, - or _' })
		}
		res.json(ratings.createProfile(name))
	})

	app.get('/api/watched', async (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		try {
			const authKey = await getAuthKey()
			const libraryItems = await stremioApi.fetchLibrary(authKey)
			const historyDays = Number(process.env.HISTORY_DAYS) || 365
			const since = Date.now() - historyDays * 24 * 60 * 60 * 1000
			const judgements = ratings.forProfile(profile)

			const watched = libraryItems
				.filter((item) => isRecentlyWatched(item, since))
				.sort((a, b) => new Date(b.state.lastWatched) - new Date(a.state.lastWatched))
				.map((item) => ({
					id: item._id,
					name: item.name,
					type: item.type,
					poster: item.poster,
					lastWatched: item.state.lastWatched,
					rating: judgements[item._id]?.rating ?? null,
					unseen: judgements[item._id]?.unseen === true
				}))

			res.json(watched)
		} catch (err) {
			res.status(500).json({ error: err.message })
		}
	})

	app.get('/api/deck', async (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const types = deck.TYPES.includes(req.query.type) ? [req.query.type] : deck.TYPES
		// The page asks for extra cards to cover the ones it already holds or skipped.
		const count = Math.min(Math.max(Number.parseInt(req.query.count, 10) || DECK_BATCH, 1), MAX_DECK_COUNT)
		try {
			const tmdbClient = tmdb.client(process.env.TMDB_API_KEY)
			res.json(await deck.nextCards({ tmdbClient, profile, types, count }))
		} catch (err) {
			res.status(500).json({ error: err.message })
		}
	})

	// Temporary: lists "unseen" titles, so that /triage.html can split them
	// into "haven't seen" and "not interested".
	app.get('/api/unseen', (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const judgements = ratings.forProfile(profile)
		const pool = cache.read('deck-pool.json')
		const cards = new Map(deck.TYPES.flatMap((type) => pool?.[type]?.items || []).map((card) => [card.id, card]))
		const unseen = Object.entries(judgements)
			.filter(([, judgement]) => judgement.unseen)
			.map(([id]) => cards.get(id) || { id, name: id })
		res.json(unseen)
	})

	app.post('/api/ratings', (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const { id } = req.body
		if (!id) return res.status(400).json({ error: 'missing id' })

		const { judgement, error } = ratings.parseJudgement(req.body)
		if (error) return res.status(400).json({ error })
		res.json(ratings.judge(profile, id, judgement))
	})

	app.get('/api/refresh-status', (req, res) => {
		const data = cache.read('recommendations.json')
		res.json({ updatedAt: data?.updatedAt || null })
	})

	app.post('/api/refresh', (req, res) => {
		refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
		res.json({ started: true })
	})

	return app
}

module.exports = { createServer }
