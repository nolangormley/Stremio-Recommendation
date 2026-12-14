// The /rate page: profiles, mode tabs and the Quick-fire deck. The other modes
// are in history.js, feedback.js and formats.js, and all of them draw their
// title with renderStage() from stage.js.

const BATCH = 20
const PREFETCH_BELOW = 6

const state = {
	profile: loadSetting('profile'),
	tab: loadSetting('tab') || 'deck',
	type: loadSetting('type') || '',
	queue: [],
	skipped: new Set(),
	undoStack: [],
	ratedThisSession: 0,
	fetching: null,
	deckEpoch: 0,
	exhausted: false,
	anchors: {}
}

function loadSetting(key) {
	try { return localStorage.getItem(key) } catch { return null }
}

function saveSetting(key, value) {
	try { localStorage.setItem(key, value) } catch {}
}

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

function setStatus(message, isError = false) {
	if (typeof clearToastTimer === 'function') clearToastTimer()
	const status = document.getElementById('status')
	status.textContent = message
	status.classList.toggle('error', isError)
}

// Mutations run one at a time in the order the user made them, so an answer
// and the undo right after it reach the server in that order.
let mutationQueue = Promise.resolve()
function queueMutation(request) {
	const run = mutationQueue.then(request)
	mutationQueue = run.catch(() => {})
	return run
}

async function api(path, body) {
	const res = await fetch(path, body === undefined ? {} : {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	})
	const data = await res.json()
	if (!res.ok) throw new Error(data.error || res.statusText)
	return data
}

function saveJudgement(id, judgement) {
	return queueMutation(() => api('/api/ratings', { profile: state.profile, id, ...judgement }))
		.catch((err) => {
			setStatus(`Could not save: ${err.message}`, true)
			return null
		})
}

// Profiles

async function renderProfiles() {
	const profiles = await api('/api/profiles')
	if (!profiles.includes(state.profile)) state.profile = profiles[0] || null

	const container = document.getElementById('profiles')
	container.replaceChildren(...profiles.map((name) => el('button', {
		className: `person${name === state.profile ? ' active' : ''}`,
		title: `Rate as ${name}`,
		ariaPressed: String(name === state.profile),
		onclick: () => selectProfile(name)
	}, [el('span', { className: 'person-initial', textContent: name[0].toUpperCase() }), el('span', { className: 'person-name', textContent: name })])))

	if (state.profile) loadAnchors()
	document.getElementById('setup').hidden = Boolean(state.profile)
	document.getElementById('app').hidden = !state.profile
}

// Titles this profile already rated, per type and score, for the rating bar.
function loadAnchors() {
	const profile = state.profile
	api(`/api/anchors?profile=${encodeURIComponent(profile)}`)
		.then((anchors) => { if (state.profile === profile) state.anchors = anchors })
		.catch(() => {})
}

async function selectProfile(name) {
	state.profile = name
	state.anchors = {}
	state.ratedThisSession = 0
	saveSetting('profile', name)
	resetDeck()
	await renderProfiles()
	renderTab()
}

document.getElementById('addProfile').onclick = async () => {
	const name = prompt('Name')
	if (!name) return
	try {
		await api('/api/profiles', { name })
		await selectProfile(name.trim())
	} catch (err) {
		setStatus(err.message, true)
	}
}

// Tabs

function renderTab() {
	document.querySelectorAll('[data-tab]').forEach((btn) => btn.classList.toggle('active', btn.dataset.tab === state.tab))
	document.getElementById('deckView').hidden = state.tab !== 'deck'
	document.getElementById('historyView').hidden = state.tab !== 'history'
	document.getElementById('feedbackView').hidden = state.tab !== 'feedback'
	document.getElementById('formatsView').hidden = state.tab !== 'formats'
	setStatus('')
	if (state.tab === 'deck') showCard()
	else if (state.tab === 'history') loadHistory()
	else if (state.tab === 'feedback') loadFeedback()
	else loadFormats()
}

document.querySelectorAll('[data-tab]').forEach((btn) => {
	btn.onclick = () => {
		state.tab = btn.dataset.tab
		saveSetting('tab', state.tab)
		renderTab()
	}
})

// Quick-fire deck

function resetDeck() {
	state.queue = []
	state.skipped = new Set()
	state.undoStack = []
	state.exhausted = false
	state.fetching = null
	state.deckEpoch += 1
}

function renderTypes() {
	document.querySelectorAll('[data-type]').forEach((btn) => btn.classList.toggle('active', btn.dataset.type === state.type))
}

document.querySelectorAll('[data-type]').forEach((btn) => {
	btn.onclick = () => {
		state.type = btn.dataset.type
		saveSetting('type', state.type)
		resetDeck()
		renderTypes()
		showCard()
	}
})

// The server returns the first unjudged cards in a fixed order, so the page
// asks for enough extra to cover the cards it already holds or skipped.
function fetchCards() {
	if (state.fetching || state.exhausted) return state.fetching
	const epoch = state.deckEpoch
	const profile = state.profile
	const type = state.type
	const held = new Set([...state.skipped, ...state.queue.map((card) => card.id)])
	const params = new URLSearchParams({ profile, count: BATCH + held.size })
	if (type) params.set('type', type)
	const current = () => epoch === state.deckEpoch && profile === state.profile && type === state.type

	const request = api(`/api/deck?${params}`)
		.then((cards) => {
			if (!current()) return
			const fresh = cards.filter((card) => !held.has(card.id))
			if (!fresh.length) state.exhausted = true
			state.queue.push(...fresh)
			for (const card of fresh.slice(0, 3)) if (card.poster) new Image().src = card.poster
		})
		.catch((err) => { if (current()) setStatus(`Could not load titles: ${err.message}`, true) })
		.finally(() => { if (state.fetching === request) state.fetching = null })
	state.fetching = request
	return request
}

async function showCard() {
	renderTypes()
	updateCounter()
	const container = document.getElementById('card')

	if (!state.queue.length) {
		stageEmpty(container, 'Loading…', true)
		await fetchCards()
	}
	if (state.queue.length < PREFETCH_BELOW) fetchCards()

	const card = state.queue[0]
	if (!card) {
		stageEmpty(container, 'Nothing left to rate here. Try another filter.')
		return
	}

	document.getElementById('deckKeys').hidden = Boolean(card.pair)
	if (card.pair) {
		renderPair(container, card, (outcome) => decide(outcome))
		return
	}
	renderStage(container, {
		card,
		eyebrow: deckEyebrow(card),
		media: true,
		controls: ratingStrip((rating) => decide('rate', rating), card),
		secondary: card.rerate ? [quietButton('Skip', () => decide('skip'))] : [
			quietButton("Haven't seen", () => decide('unseen')),
			quietButton('Not interested', () => decide('notInterested')),
			...(card.watched ? [quietButton('Barely watched', () => decide('dismissed'), 'Played briefly, no rating')] : []),
			quietButton('Skip', () => decide('skip'))
		],
		upNext: state.queue.slice(1)
	})
}

function deckEyebrow(card) {
	if (card.rerate) return 'Rate it again · you rated this a while ago'
	if (card.watched) return `In your Stremio history · ${new Date(card.lastWatched).toLocaleDateString()}`
	if (card.seenBy) return `Rated by ${card.seenBy}`
	return ''
}

function updateCounter() {
	document.getElementById('counter').textContent = state.ratedThisSession
		? `${state.ratedThisSession} rated this session`
		: ''
}

const DECK_TOASTS = {
	rate: (card, rating) => `${card.rerate ? 'Rated again' : 'Rated'} ${card.name} ${rating}`,
	unseen: (card) => `${card.name}: haven't seen`,
	notInterested: (card) => `${card.name}: not interested`,
	dismissed: (card) => `${card.name}: barely watched`,
	skip: (card) => `Skipped ${card.name || 'the pair'}`,
	first: (card) => `${card.pair[0].name} over ${card.pair[1].name}`,
	second: (card) => `${card.pair[1].name} over ${card.pair[0].name}`,
	tie: (card) => `${card.pair[0].name} and ${card.pair[1].name}: about the same`
}

// A re-rate card is already rated, so only a new rating or a skip makes sense.
function cardActions(card) {
	if (card.pair) return ['first', 'second', 'tie', 'skip']
	if (card.rerate) return ['rate', 'skip']
	return ['rate', 'unseen', 'notInterested', 'dismissed', 'skip']
}

function decide(action, rating) {
	const card = state.queue[0]
	if (!card || !cardActions(card).includes(action)) return
	state.queue.shift()
	state.undoStack.push({ card, action })

	if (card.pair && action !== 'skip') {
		comparePair(card, action)
		actionToast(DECK_TOASTS[action](card), undo)
		showCard()
		return
	}

	if (action === 'rate') {
		state.ratedThisSession += 1
		saveJudgement(card.id, { rating, ...(card.rerate ? { rerate: true } : {}) })
	} else if (action === 'unseen') {
		saveJudgement(card.id, { unseen: true })
	} else if (action === 'notInterested') {
		saveJudgement(card.id, { notInterested: true })
	} else if (action === 'dismissed') {
		saveJudgement(card.id, { dismissed: true })
	} else {
		state.skipped.add(card.id)
	}
	actionToast(DECK_TOASTS[action](card, rating), undo)
	showCard()
}

function comparePair(card, outcome) {
	const [first, second] = card.pair
	return queueMutation(() => api('/api/comparisons', { profile: state.profile, first: first.id, second: second.id, outcome }))
		.catch((err) => {
			setStatus(`Could not save: ${err.message}`, true)
			return null
		})
}

function undo() {
	const last = state.undoStack.pop()
	if (!last) return
	setStatus('')
	if (last.action === 'skip') state.skipped.delete(last.card.id)
	else if (last.card.pair) comparePair(last.card, null)
	else saveJudgement(last.card.id, last.card.rerate ? { rating: null, rerate: true } : { undo: true })
	if (last.action === 'rate') state.ratedThisSession -= 1
	state.queue.unshift(last.card)
	showCard()
}

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'deck' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	if (shortcutBlocked(event)) return
	const key = event.key.toLowerCase()
	if (state.queue[0]?.pair) {
		const action = { 1: 'first', 2: 'second', e: 'tie', s: 'skip' }[key]
		if (action) decide(action)
		else if (key === 'z' || key === 'backspace') undo()
		else return
		event.preventDefault()
		return
	}
	if (/^[0-9]$/.test(key)) decide('rate', key === '0' ? 10 : Number(key))
	else if (key === 'n') decide('unseen')
	else if (key === 'x') decide('notInterested')
	else if (key === 'd' && state.queue[0]?.watched) decide('dismissed')
	else if (key === 's') decide('skip')
	else if (key === 'z' || key === 'backspace') undo()
	else return
	event.preventDefault()
})
