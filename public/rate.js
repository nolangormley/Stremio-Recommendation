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
	deckError: null,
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
	const bar = document.getElementById('statusBar')
	const text = document.getElementById('status')
	bar.classList.toggle('error', isError)
	bar.querySelectorAll('button').forEach((button) => button.remove())
	text.textContent = message
	bar.hidden = !message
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
	const text = await res.text()
	let data = {}
	try { data = text ? JSON.parse(text) : {} } catch { data = {} }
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
	container.replaceChildren(...profiles.map((name) => {
		const active = name === state.profile
		const button = el('button', {
			className: `person${active ? ' active' : ''}`,
			title: `Rate as ${name}`,
			onclick: () => selectProfile(name)
		}, [el('span', { className: 'person-initial', textContent: name[0].toUpperCase() }), el('span', { className: 'person-name', textContent: name })])
		button.setAttribute('aria-pressed', String(active))
		return button
	}))

	if (state.profile) loadAnchors()
	const setup = document.getElementById('setup')
	setup.classList.remove('error-panel')
	setup.textContent = 'Add a person to start rating.'
	setup.hidden = Boolean(state.profile)
	document.getElementById('app').hidden = !state.profile
}

function showProfileError(err) {
	const setup = document.getElementById('setup')
	setup.hidden = false
	setup.classList.add('error-panel')
	setup.replaceChildren(
		el('p', { textContent: `Could not load profiles: ${err.message}` }),
		el('button', { className: 'btn-sm', type: 'button', textContent: 'Retry', onclick: () => initRatePage() })
	)
	document.getElementById('app').hidden = true
}

async function initRatePage() {
	try {
		await renderProfiles()
	} catch (err) {
		showProfileError(err)
		return
	}
	if (!state.profile) return
	renderTab()
	loadQuestions(() => state.profile)
}

// Titles this profile already rated, per type and score, for the rating bar.
function loadAnchors() {
	const profile = state.profile
	api(`/api/anchors?profile=${encodeURIComponent(profile)}`)
		.then((anchors) => { if (state.profile === profile) state.anchors = anchors })
		.catch(() => {})
}

async function selectProfile(name) {
	const previous = state.profile
	state.profile = name
	state.anchors = {}
	state.ratedThisSession = 0
	saveSetting('profile', name)
	resetDeck()
	try {
		await renderProfiles()
	} catch (err) {
		state.profile = previous
		showProfileError(err)
		return
	}
	renderTab()
}

const addProfileDialog = document.getElementById('addProfileDialog')
const addProfileInput = document.getElementById('profileName')
const addProfileError = document.getElementById('addProfileError')
const addProfileSubmit = document.querySelector('#addProfileForm [type="submit"]')

document.getElementById('addProfile').onclick = () => {
	addProfileInput.value = ''
	addProfileError.textContent = ''
	addProfileSubmit.disabled = false
	addProfileDialog.showModal()
	addProfileInput.focus()
}
document.getElementById('addProfileClose').onclick = () => addProfileDialog.close()
document.getElementById('addProfileCancel').onclick = () => addProfileDialog.close()
document.getElementById('addProfileForm').onsubmit = async (event) => {
	event.preventDefault()
	const name = addProfileInput.value.trim()
	if (!name) {
		addProfileError.textContent = 'Enter a name.'
		addProfileInput.focus()
		return
	}
	addProfileSubmit.disabled = true
	addProfileError.textContent = ''
	try {
		await api('/api/profiles', { name })
		addProfileDialog.close()
		await selectProfile(name)
	} catch (err) {
		addProfileSubmit.disabled = false
		addProfileError.textContent = err.message
	}
}

// Tabs

function renderTab() {
	document.querySelectorAll('[data-tab]').forEach((btn) => {
		const active = btn.dataset.tab === state.tab
		btn.classList.toggle('active', active)
		btn.setAttribute('aria-selected', String(active))
		if (active) btn.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'auto' })
	})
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
	state.deckError = null
	state.fetching = null
	state.deckEpoch += 1
}

function renderTypes() {
	document.querySelectorAll('[data-type]').forEach((btn) => {
		const active = btn.dataset.type === state.type
		btn.classList.toggle('active', active)
		btn.setAttribute('aria-pressed', String(active))
	})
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
			state.deckError = null
			const fresh = cards.filter((card) => !held.has(card.id))
			if (!fresh.length) state.exhausted = true
			state.queue.push(...fresh)
			for (const card of fresh.slice(0, 3)) if (card.poster) new Image().src = card.poster
		})
		.catch((err) => {
			if (!current()) return
			state.deckError = err.message
			setStatus(`Could not load titles: ${err.message}`, true)
		})
		.finally(() => { if (state.fetching === request) state.fetching = null })
	state.fetching = request
	return request
}

async function showCard() {
	renderTypes()
	updateCounter()
	const container = document.getElementById('card')

	const showDeckError = () => stageError(container, `Could not load titles: ${state.deckError}`, () => {
		state.deckError = null
		showCard()
	})
	if (!state.queue.length && state.deckError) {
		showDeckError()
		return
	}
	if (!state.queue.length) {
		stageEmpty(container, 'Loading…', true)
		await fetchCards()
	}
	if (state.deckError && !state.queue.length) {
		showDeckError()
		return
	}
	if (state.queue.length < PREFETCH_BELOW) fetchCards()

	const card = state.queue[0]
	if (!card) {
		stageEmpty(container, 'Nothing left to rate here. Try another filter.')
		return
	}

	const keys = document.getElementById('deckKeys')
	keys.hidden = Boolean(card.pair)
	if (card.pair) {
		renderPair(container, card, (outcome) => decide(outcome))
		return
	}
	keys.innerHTML = card.rerate
		? '<kbd>1</kbd>–<kbd>9</kbd> <kbd>0</kbd> rate · <kbd>S</kbd> skip · <kbd>Z</kbd> undo'
		: '<kbd>1</kbd>–<kbd>9</kbd> <kbd>0</kbd> rate · <kbd>N</kbd> haven\'t seen · <kbd>X</kbd> not interested · <kbd>D</kbd> barely watched · <kbd>S</kbd> skip · <kbd>Z</kbd> undo'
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
	if (!last) return false
	setStatus('')
	if (last.action === 'skip') state.skipped.delete(last.card.id)
	else if (last.card.pair) comparePair(last.card, null)
	else saveJudgement(last.card.id, last.card.rerate ? { rating: null, rerate: true } : { undo: true })
	if (last.action === 'rate') state.ratedThisSession -= 1
	state.queue.unshift(last.card)
	showCard()
	return true
}

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'deck' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	if (shortcutBlocked(event)) return
	if (event.key === 'GoBack' || event.key === 'BrowserBack') {
		if (undo()) event.preventDefault()
		return
	}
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
