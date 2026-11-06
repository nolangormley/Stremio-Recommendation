// The Feedback tab. It uses state, api(), el(), setStatus(), saveJudgement(),
// loadSetting() and saveSetting() from rate.html.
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
	fetching: null
}

function resetFeedback() {
	feedback.queue = []
	feedback.handled = new Set()
	feedback.undoStack = []
	feedback.progress = null
}

function fetchFeedback() {
	if (feedback.fetching) return feedback.fetching
	const params = new URLSearchParams({ profile: state.profile, mode: feedback.mode })
	feedback.fetching = api(`/api/feedback?${params}`)
		.then((data) => {
			const queued = new Set(feedback.queue.map((card) => card.id))
			feedback.queue.push(...data.cards.filter((card) => !feedback.handled.has(card.id) && !queued.has(card.id)))
			feedback.progress = data.progress
			for (const card of feedback.queue.slice(0, 3)) new Image().src = card.poster
		})
		.catch((err) => setStatus(`Could not load feedback: ${err.message}`, true))
		.finally(() => { feedback.fetching = null })
	return feedback.fetching
}

async function loadFeedback() {
	document.querySelectorAll('[data-feedback-mode]').forEach((btn) => {
		btn.classList.toggle('active', btn.dataset.feedbackMode === feedback.mode)
	})
	document.getElementById('feedbackNote').textContent = MODE_NOTES[feedback.mode]
	resetFeedback()
	document.getElementById('feedbackCard').replaceChildren(el('div', { className: 'empty loading', textContent: 'Loading…' }))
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
		const message = feedback.mode === 'test'
			? (progress ? 'Test set done. Thanks! Switch to Picks.' : 'The test set is built on the next refresh.')
			: 'No more picks right now. They refill after the next rebuild.'
		container.replaceChildren(el('div', { className: 'empty', textContent: message }))
		return
	}
	if (feedback.queue.length < REFILL_BELOW) fetchFeedback()

	const [media, player] = mediaControls(card)
	const buttons = (group) => el('div', { className: `verdicts ${group}` }, VERDICTS
		.filter((verdict) => verdict.group === group)
		.map((verdict) => el('button', { textContent: verdict.label, className: verdict.className, onclick: () => decideFeedback(verdict) })))

	container.replaceChildren(el('article', { className: 'title-card title-card--hero compact' }, [
		detailTrigger(el('img', { className: 'title-card-poster', src: card.poster, alt: '' }), card, () => [state.profile]),
		el('div', { className: 'title-card-body' }, [
			progress ? el('div', { className: 'progress' }, [el('div', { style: `width: ${(100 * progress.done) / progress.total}%` })]) : '',
			detailTrigger(el('h2', { className: 'title-card-title', textContent: card.name }), card, () => [state.profile], { focus: false }),
			el('div', { className: 'title-card-meta', textContent: [card.year, card.type === 'series' ? 'Show' : 'Movie'].filter(Boolean).join(' · ') }),
			el('p', { className: 'title-card-overview', textContent: card.overview }),
			cardChips(card),
			media,
			player,
			el('div', { className: 'verdict-label eyebrow', textContent: 'Seen it' }),
			buttons('seen'),
			el('div', { className: 'verdict-label eyebrow', textContent: "Haven't seen it" }),
			buttons('unseen'),
			el('div', { className: 'actions' }, [
				el('button', { textContent: 'Skip', onclick: skipFeedback }),
				el('button', { textContent: 'Undo', disabled: !feedback.undoStack.length, onclick: undoFeedback })
			])
		])
	]))
}

function decideFeedback(verdict) {
	const card = feedback.queue.shift()
	if (!card) return
	const holdout = feedback.mode === 'test' ? { holdout: true } : {}
	const source = card.source ? { source: card.source } : {}
	saveJudgement(card.id, { ...verdict.judgement, ...holdout, ...source })
	feedback.handled.add(card.id)
	feedback.undoStack.push(card)
	if (feedback.progress) feedback.progress.done += 1
	renderFeedback()
}

function skipFeedback() {
	const card = feedback.queue.shift()
	if (!card) return
	feedback.handled.add(card.id)
	renderFeedback()
}

function undoFeedback() {
	const card = feedback.undoStack.pop()
	if (!card) return
	saveJudgement(card.id, { rating: null })
	feedback.handled.delete(card.id)
	feedback.queue.unshift(card)
	if (feedback.progress) feedback.progress.done -= 1
	renderFeedback()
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
	const key = event.key.toLowerCase()
	const verdict = VERDICTS.find((option) => option.key === key)
	if (verdict) decideFeedback(verdict)
	else if (key === 's') skipFeedback()
	else if (key === 'z' || key === 'backspace') undoFeedback()
	else return
	event.preventDefault()
})
