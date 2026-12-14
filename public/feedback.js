// The Feedback tab. It uses state, api(), el(), setStatus(), saveJudgement(),
// loadSetting() and saveSetting() from rate.js, and renderStage() from stage.js.
//
// Following the elicitation research, a card never shows a predicted score
// or the reason for a pick (people anchor on them), and engine picks look
// the same as the random exploration titles mixed in with them.

const VERDICTS = [
	{ key: '1', label: 'Loved it', judgement: { verdict: 'loved' }, group: 'seen', className: 'high' },
	{ key: '2', label: 'It was fine', judgement: { verdict: 'fine' }, group: 'seen', className: '' },
	{ key: '3', label: "Didn't like it", judgement: { verdict: 'disliked' }, group: 'seen', className: 'low' },
	{ key: '4', label: "Yes, I'd watch this", judgement: { verdict: 'want' }, group: 'unseen', className: 'high' },
	// "Not sure" counts for nothing, so uncertainty does not turn into a false "want".
	{ key: '5', label: 'Not sure', judgement: { verdict: 'maybe' }, group: 'unseen', className: '' },
	{ key: '6', label: 'Not for me', judgement: { notInterested: true }, group: 'unseen', className: 'low' }
]
const REFILL_BELOW = 4
const MODE_NOTES = {
	picks: 'Mostly titles the engine would pick for you, with some random titles mixed in. Your answers update your picks.',
	test: 'Random titles that measure how good the engine is. Answer honestly: these never change your picks.'
}

const feedback = {
	mode: loadSetting('feedbackMode') === 'test' ? 'test' : 'picks',
	queue: [],
	// Titles answered or skipped in this visit, so a refill does not show them again.
	handled: new Set(),
	undoStack: [],
	progress: null,
	fetching: null,
	epoch: 0,
	error: null
}

function resetFeedback() {
	feedback.epoch += 1
	feedback.fetching = null
	feedback.queue = []
	feedback.handled = new Set()
	feedback.undoStack = []
	feedback.progress = null
	feedback.error = null
}

function fetchFeedback() {
	if (feedback.fetching) return feedback.fetching
	const epoch = feedback.epoch
	const profile = state.profile
	const mode = feedback.mode
	const params = new URLSearchParams({ profile, mode })
	const request = api(`/api/feedback?${params}`)
		.then((data) => {
			if (epoch !== feedback.epoch || profile !== state.profile || mode !== feedback.mode) return
			feedback.error = null
			const queued = new Set(feedback.queue.map((card) => card.id))
			feedback.queue.push(...data.cards.filter((card) => !feedback.handled.has(card.id) && !queued.has(card.id)))
			feedback.progress = data.progress
			for (const card of feedback.queue.slice(0, 3)) new Image().src = card.poster
		})
		.catch((err) => {
			if (epoch !== feedback.epoch) return
			feedback.error = err.message
			setStatus(`Could not load feedback: ${err.message}`, true)
		})
		.finally(() => { if (feedback.fetching === request) feedback.fetching = null })
	feedback.fetching = request
	return request
}

async function loadFeedback() {
	document.querySelectorAll('[data-feedback-mode]').forEach((btn) => {
		const active = btn.dataset.feedbackMode === feedback.mode
		btn.classList.toggle('active', active)
		btn.setAttribute('aria-pressed', String(active))
	})
	document.getElementById('feedbackNote').textContent = MODE_NOTES[feedback.mode]
	resetFeedback()
	stageEmpty(document.getElementById('feedbackCard'), 'Loading…', true)
	await fetchFeedback()
	renderFeedback()
}

function renderFeedback() {
	const counter = document.getElementById('feedbackCounter')
	const container = document.getElementById('feedbackCard')
	const progress = feedback.progress
	counter.textContent = progress ? `${progress.done} / ${progress.total}` : `${feedback.undoStack.length} answered`

	const card = feedback.queue[0]
	if (!card) {
		if (feedback.error) {
			stageError(container, `Could not load feedback: ${feedback.error}`, () => loadFeedback())
			return
		}
		const message = feedback.mode === 'test'
			? (progress ? 'Test set done. Thanks! Switch to Picks.' : 'The test set is built on the next refresh.')
			: 'No more picks right now. They refill after the next rebuild.'
		stageEmpty(container, message)
		return
	}
	if (feedback.queue.length < REFILL_BELOW) fetchFeedback()

	const group = (name, label) => el('div', { className: 'answer-group' }, [
		el('div', { className: 'answer-group-label', textContent: label }),
		answerRow(VERDICTS
			.filter((verdict) => verdict.group === name)
			.map((verdict) => ({ ...verdict, onclick: () => decideFeedback(verdict) })))
	])

	renderStage(container, {
		card,
		media: true,
		progress: progress ? (100 * progress.done) / progress.total : null,
		controls: el('div', { className: 'answer-groups' }, [group('seen', 'Seen it'), group('unseen', "Haven't seen it")]),
		secondary: [quietButton('Skip', skipFeedback)],
		upNext: feedback.queue.slice(1)
	})
}

function decideFeedback(verdict) {
	const card = feedback.queue.shift()
	if (!card) return
	const holdout = feedback.mode === 'test' || card.testSet ? { holdout: true, testSet: true } : {}
	const source = card.source ? { source: card.source } : {}
	saveJudgement(card.id, { ...verdict.judgement, ...holdout, ...source })
	feedback.handled.add(card.id)
	feedback.undoStack.push({ card, saved: true })
	if (feedback.progress) feedback.progress.done += 1
	actionToast(`${card.name}: ${verdict.label.toLowerCase()}`, undoFeedback)
	renderFeedback()
}

function skipFeedback() {
	const card = feedback.queue.shift()
	if (!card) return
	feedback.handled.add(card.id)
	feedback.undoStack.push({ card, saved: false })
	actionToast(`Skipped ${card.name}`, undoFeedback)
	renderFeedback()
}

function undoFeedback() {
	const last = feedback.undoStack.pop()
	if (!last) return false
	setStatus('')
	if (last.saved) {
		saveJudgement(last.card.id, { undo: true })
		if (feedback.progress) feedback.progress.done -= 1
	}
	feedback.handled.delete(last.card.id)
	feedback.queue.unshift(last.card)
	renderFeedback()
	return true
}

document.querySelectorAll('[data-feedback-mode]').forEach((btn) => {
	btn.onclick = () => {
		feedback.mode = btn.dataset.feedbackMode
		saveSetting('feedbackMode', feedback.mode)
		loadFeedback()
	}
})

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'feedback' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	if (shortcutBlocked(event)) return
	if (event.key === 'GoBack' || event.key === 'BrowserBack') {
		if (undoFeedback()) event.preventDefault()
		return
	}
	const key = event.key.toLowerCase()
	const verdict = VERDICTS.find((option) => option.key === key)
	if (verdict) decideFeedback(verdict)
	else if (key === 's') skipFeedback()
	else if (key === 'z' || key === 'backspace') undoFeedback()
	else return
	event.preventDefault()
})
