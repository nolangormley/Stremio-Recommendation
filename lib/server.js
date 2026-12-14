const path = require('path')
const express = require('express')
const { getRouter } = require('stremio-addon-sdk')
const stremioApi = require('./stremioApi')
const tmdb = require('./tmdb')
const deck = require('./deck')
const { getAuthKey, refresh, refreshSoon, refreshStatus } = require('./refresh')
const { pendingHistory } = require('./history')
const { feedbackQueue } = require('./feedback')
const { withDetails } = require('./details')
const cache = require('./cache')
const { withKeywords, PICKS_FILE } = require('./engine')
const { liveRequest } = require('./live')
const questions = require('./questions')
const ratings = require('./ratings')
const formatLabels = require('./formatLabels')
const warningOverrides = require('./warningOverrides')
const check = require('./check')
const { withWarningSources } = require('./warningSources')
const { trackOrigin, posterHandler } = require('./poster')
const similar = require('./similar')
const { isImdbId } = require('./ids')

const DECK_BATCH = 20
const MAX_DECK_COUNT = 500
const FEEDBACK_BATCH = 20
const FORMAT_BATCH = 20
// Minutes after the last rating before the recommendations rebuild.
const AUTO_REFRESH_MINUTES = Number(process.env.AUTO_REFRESH_MINUTES) || 5

function requireProfile(req, res) {
	const profile = req.query.profile ?? req.body?.profile
	if (!ratings.listProfiles().includes(profile)) {
		res.status(400).json({ error: `unknown profile: ${profile}` })
		return null
	}
	return profile
}

async function profileHistory(profile) {
	const authKey = await getAuthKey()
	const libraryItems = await stremioApi.fetchRecentLibrary(authKey)
	const historyDays = Number(process.env.HISTORY_DAYS) || 365
	const since = Date.now() - historyDays * 24 * 60 * 60 * 1000
	return pendingHistory(libraryItems, ratings.forProfile(profile), since)
}

function createServer(addonInterface) {
	const app = express()
	app.use(express.json())

	app.use(trackOrigin)
	app.use(getRouter(addonInterface))
	// Stremio opens this page from the addon's Configure button. It builds the install address with the chosen settings.
	app.get('/configure', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'configure.html')))
	app.get('/poster/:level/:id.jpg', posterHandler)
	app.use(express.static(path.join(__dirname, '..', 'public')))
	app.get('/rate', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'rate.html')))

	app.get('/api/profiles', (req, res) => res.json(ratings.listProfiles()))

	app.post('/api/profiles', (req, res) => {
		const { name } = req.body || {}
		if (!ratings.isValidProfileName(name)) {
			return res.status(400).json({ error: 'name must be 1-24 letters, digits, spaces, - or _ and not reserved' })
		}
		res.json(ratings.createProfile(name))
	})

	app.get('/api/watched', async (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		try {
			res.json(await profileHistory(profile))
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
		// Without the Stremio history, the deck still serves the TMDB pool.
		const watched = await profileHistory(profile).catch(() => [])
		try {
			const tmdbClient = tmdb.client(process.env.TMDB_API_KEY)
			const cards = await deck.nextCards({ tmdbClient, profile, types, count, watched })
			const firstCards = await withDetails(cards.filter((card) => card.watched), tmdbClient)
			res.json(withWarningSources(withKeywords([...firstCards, ...cards.filter((card) => !card.watched)], cache.read(PICKS_FILE))))
		} catch (err) {
			res.status(500).json({ error: err.message })
		}
	})

	app.get('/api/anchors', (req, res) => {
		const profile = requireProfile(req, res)
		if (profile) res.json(deck.ratingAnchors(profile))
	})

	app.get('/api/feedback', async (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const mode = req.query.mode === 'test' ? 'test' : 'picks'
		try {
			const queue = await feedbackQueue({
				profile,
				judgements: ratings.forProfile(profile),
				mode,
				count: FEEDBACK_BATCH,
				tmdbClient: tmdb.client(process.env.TMDB_API_KEY)
			})
			res.json({ ...queue, cards: withWarningSources(queue.cards) })
		} catch (err) {
			res.status(500).json({ error: err.message })
		}
	})

	app.get('/api/formats', async (req, res) => {
		if (!requireProfile(req, res)) return
		try {
			const libraryItems = await stremioApi.fetchRecentLibrary(await getAuthKey()).catch(() => [])
			const queue = await formatLabels.labelQueue({
				libraryItems,
				seriesInfo: async (ids) => (await liveRequest('/series', { ids })).series,
				count: FORMAT_BATCH
			})
			const cards = await withDetails(queue.cards, tmdb.client(process.env.TMDB_API_KEY))
			res.json({ ...queue, cards })
		} catch (err) {
			res.status(err.status || 500).json({ error: err.message })
		}
	})

	app.post('/api/formats', (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const { id } = req.body || {}
		if (!isImdbId(id)) return res.status(400).json({ error: 'id must be an IMDb id' })
		const { format, error } = formatLabels.parseLabel(req.body)
		if (error) return res.status(400).json({ error })
		res.json(formatLabels.saveLabel(id, format, profile))
		refreshSoon(AUTO_REFRESH_MINUTES * 60 * 1000)
	})

	// A household label for a title's content warning. The rows and pages read it at once, so no refresh is needed.
	app.post('/api/warnings', (req, res) => {
		const { id, profile } = req.body || {}
		if (!isImdbId(id)) return res.status(400).json({ error: 'id must be an IMDb id' })
		const { level, error } = warningOverrides.parseOverride(req.body || {})
		if (error) return res.status(400).json({ error })
		const by = profile === 'household' || ratings.listProfiles().includes(profile) ? profile : 'household'
		res.json(warningOverrides.saveOverride(id, level, by))
	})

	app.get('/check', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'check.html')))

	app.get('/api/check', async (req, res) => {
		const { query, error } = check.parseQuery(req.query.q)
		if (error) return res.status(400).json({ error })
		try {
			const results = await check.checkTitles(query, tmdb.client(process.env.TMDB_API_KEY), { lookUpDdd: req.query.ddd === '1' })
			res.json({ results, dddEnabled: Boolean(process.env.DDD_API_KEY) })
		} catch (err) {
			res.status(500).json({ error: err.message })
		}
	})

	app.get('/live', (req, res) => res.sendFile(path.join(__dirname, '..', 'public', 'live.html')))

	app.get('/api/live/options', async (req, res) => {
		try {
			const { genres, vibes = [] } = await liveRequest('/options')
			res.json({ profiles: ratings.listProfiles(), genres, vibes })
		} catch (err) {
			res.status(err.status || 500).json({ error: err.message })
		}
	})

	app.post('/api/live', async (req, res) => {
		const members = req.body?.members
		const profiles = ratings.listProfiles()
		if (!Array.isArray(members) || !members.length || !members.every((member) => profiles.includes(member))) {
			return res.status(400).json({ error: 'members must be known profiles' })
		}
		try {
			const { picks } = await liveRequest('/recommend', req.body)
			const cards = picks.map((pick) => ({
				...pick,
				type: pick.kind,
				poster: `https://images.metahub.space/poster/medium/${pick.id}/img`
			}))
			res.json({ picks: withWarningSources(await withDetails(cards, tmdb.client(process.env.TMDB_API_KEY))) })
		} catch (err) {
			res.status(err.status || 500).json({ error: err.message })
		}
	})

	app.get('/api/similar', async (req, res) => {
		const { error, ...query } = similar.parseSimilarQuery(req.query, ratings.listProfiles())
		if (error) return res.status(400).json({ error })
		try {
			const { title, similar: titles } = await similar.similarTitles({ ...query, tmdbClient: tmdb.client(process.env.TMDB_API_KEY) })
			res.json({ title: title && withWarningSources([title])[0], similar: withWarningSources(titles) })
		} catch (err) {
			res.status(err.status || 500).json({ error: err.message })
		}
	})

	app.post('/api/ratings', (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const body = req.body || {}
		const { id } = body
		if (!isImdbId(id)) return res.status(400).json({ error: 'id must be an IMDb id' })

		if (body.undo === true) {
			res.json(ratings.undoJudgement(profile, id))
		} else if (body.rerate === true) {
			const { judgement, error } = ratings.rerate(profile, id, body.rating ?? null)
			if (error) return res.status(400).json({ error })
			res.json(judgement)
		} else {
			const { judgement, error } = ratings.parseJudgement(body)
			if (error) return res.status(400).json({ error })
			res.json(ratings.judge(profile, id, judgement))
		}
		refreshSoon(AUTO_REFRESH_MINUTES * 60 * 1000)
	})

	app.post('/api/comparisons', (req, res) => {
		const profile = requireProfile(req, res)
		if (!profile) return
		const { first, second, outcome } = req.body || {}
		if (!isImdbId(first) || !isImdbId(second)) return res.status(400).json({ error: 'first and second must be IMDb ids' })
		const { judgements, error } = ratings.compare(profile, first, second, outcome)
		if (error) return res.status(400).json({ error })
		res.json(judgements)
		refreshSoon(AUTO_REFRESH_MINUTES * 60 * 1000)
	})

	app.get('/api/questions', (req, res) => res.json(questions.openQuestions()))

	app.post('/api/questions/:id/answer', (req, res) => {
		const { answer, error } = questions.parseAnswer(req.body)
		if (error) return res.status(400).json({ error })
		const profile = ratings.listProfiles().includes(req.body.profile) ? req.body.profile : null
		const result = questions.answerQuestion(req.params.id, answer, profile)
		if (result.error) return res.status(result.status).json({ error: result.error })
		res.json(result.question)
	})

	app.get('/api/refresh-status', (req, res) => {
		res.json(refreshStatus())
	})

	app.post('/api/refresh', (req, res) => {
		refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
		res.json({ started: true })
	})

	app.use((err, req, res, next) => {
		if (res.headersSent) return next(err)
		if (err?.type === 'entity.parse.failed' || (err instanceof SyntaxError && err.status === 400 && 'body' in err)) {
			return res.status(400).json({ error: 'invalid JSON body' })
		}
		console.error('request failed:', err)
		res.status(err.status || 500).json({ error: err.message || 'internal server error' })
	})

	return app
}

module.exports = { createServer }
