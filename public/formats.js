// The Drop-in tab: one question per show the household knows, "can you drop
// into any episode?". The answers put a show in the Drop-in or the in-order
// Stremio row, and later measure the format rule. It uses state, api(), el()
// and setStatus() from rate.js, and renderStage() from stage.js.
//
// A card never shows the rule's guess, so the answer is not anchored on it.

const FORMAT_ANSWERS = [
	{ key: '1', label: 'Drop in anywhere', format: 'drop_in' },
	{ key: '2', label: 'Watch in order', format: 'in_order' },
	{ key: '3', label: 'Not sure', format: 'unsure' }
]
const FORMAT_REFILL_BELOW = 4

const formatDeck = {
	queue: [],
	// Shows answered or skipped in this visit, so a refill does not show them again.
	handled: new Set(),
	undoStack: [],
	progress: null,
	fetching: null,
	epoch: 0,
	error: null
}

function resetFormats() {
	formatDeck.epoch += 1
	formatDeck.fetching = null
	formatDeck.queue = []
	formatDeck.handled = new Set()
	formatDeck.undoStack = []
	formatDeck.progress = null
	formatDeck.error = null
}

function saveFormat(id, format) {
	return queueMutation(() => api('/api/formats', { profile: state.profile, id, format }))
		.catch((err) => {
			setStatus(`Could not save: ${err.message}`, true)
			return null
		})
}

function fetchFormats() {
	if (formatDeck.fetching) return formatDeck.fetching
	const epoch = formatDeck.epoch
	const profile = state.profile
	const request = api(`/api/formats?${new URLSearchParams({ profile })}`)
		.then((data) => {
			if (epoch !== formatDeck.epoch || profile !== state.profile) return
			formatDeck.error = null
			const queued = new Set(formatDeck.queue.map((card) => card.id))
			formatDeck.queue.push(...data.cards.filter((card) => !formatDeck.handled.has(card.id) && !queued.has(card.id)))
			formatDeck.progress = data.progress
			for (const card of formatDeck.queue.slice(0, 3)) new Image().src = card.poster
		})
		.catch((err) => {
			if (epoch !== formatDeck.epoch) return
			formatDeck.error = err.message
			setStatus(`Could not load shows: ${err.message}`, true)
		})
		.finally(() => { if (formatDeck.fetching === request) formatDeck.fetching = null })
	formatDeck.fetching = request
	return request
}

async function loadFormats() {
	resetFormats()
	stageEmpty(document.getElementById('formatCard'), 'Loading…', true)
	await fetchFormats()
	renderFormats()
}

function renderFormats() {
	const progress = formatDeck.progress
	document.getElementById('formatCounter').textContent = progress ? `${progress.done} / ${progress.target} decided` : ''
	const container = document.getElementById('formatCard')
	const card = formatDeck.queue[0]
	if (!card) {
		if (formatDeck.error) {
			stageError(container, `Could not load shows: ${formatDeck.error}`, () => loadFormats())
			return
		}
		stageEmpty(container, 'No more shows to decide. Rate or watch more shows to add some.')
		return
	}
	if (formatDeck.queue.length < FORMAT_REFILL_BELOW) fetchFormats()

	renderStage(container, {
		card,
		media: true,
		progress: progress ? (100 * progress.done) / progress.target : null,
		prompt: 'Can you start on any episode?',
		controls: answerRow(FORMAT_ANSWERS.map((answer) => ({ label: answer.label, onclick: () => decideFormat(answer) })), 'answers-3'),
		secondary: [quietButton('Skip', skipFormat)],
		upNext: formatDeck.queue.slice(1)
	})
}

function decideFormat(answer) {
	const card = formatDeck.queue.shift()
	if (!card) return
	saveFormat(card.id, answer.format)
	formatDeck.handled.add(card.id)
	formatDeck.undoStack.push({ card, format: answer.format, saved: true })
	if (formatDeck.progress && answer.format !== 'unsure') formatDeck.progress.done += 1
	actionToast(`${card.name}: ${answer.label.toLowerCase()}`, undoFormat)
	renderFormats()
}

function skipFormat() {
	const card = formatDeck.queue.shift()
	if (!card) return
	formatDeck.handled.add(card.id)
	formatDeck.undoStack.push({ card, saved: false })
	actionToast(`Skipped ${card.name}`, undoFormat)
	renderFormats()
}

function undoFormat() {
	const last = formatDeck.undoStack.pop()
	if (!last) return false
	setStatus('')
	if (last.saved) {
		saveFormat(last.card.id, null)
		if (formatDeck.progress && last.format !== 'unsure') formatDeck.progress.done -= 1
	}
	formatDeck.handled.delete(last.card.id)
	formatDeck.queue.unshift(last.card)
	renderFormats()
	return true
}

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'formats' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	if (shortcutBlocked(event)) return
	if (event.key === 'GoBack' || event.key === 'BrowserBack') {
		if (undoFormat()) event.preventDefault()
		return
	}
	const key = event.key.toLowerCase()
	const answer = FORMAT_ANSWERS.find((option) => option.key === key)
	if (answer) decideFormat(answer)
	else if (key === 's') skipFormat()
	else if (key === 'z' || key === 'backspace') undoFormat()
	else return
	event.preventDefault()
})
