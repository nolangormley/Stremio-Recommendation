// The Drop-in tab: one question per show the household knows, "can you drop
// into any episode?". The answers put a show in the Drop-in or the in-order
// Stremio row, and later measure the format rule. It uses state, api(), el()
// and setStatus() from rate.html.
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
	fetching: null
}

function saveFormat(id, format) {
	return api('/api/formats', { profile: state.profile, id, format })
		.catch((err) => setStatus(`Could not save: ${err.message}`, true))
}

function fetchFormats() {
	if (formatDeck.fetching) return formatDeck.fetching
	formatDeck.fetching = api(`/api/formats?${new URLSearchParams({ profile: state.profile })}`)
		.then((data) => {
			const queued = new Set(formatDeck.queue.map((card) => card.id))
			formatDeck.queue.push(...data.cards.filter((card) => !formatDeck.handled.has(card.id) && !queued.has(card.id)))
			formatDeck.progress = data.progress
			for (const card of formatDeck.queue.slice(0, 3)) new Image().src = card.poster
		})
		.catch((err) => setStatus(`Could not load shows: ${err.message}`, true))
		.finally(() => { formatDeck.fetching = null })
	return formatDeck.fetching
}

async function loadFormats() {
	formatDeck.queue = []
	formatDeck.handled = new Set()
	formatDeck.undoStack = []
	document.getElementById('formatCard').replaceChildren(el('div', { className: 'empty loading', textContent: 'Loading…' }))
	await fetchFormats()
	renderFormats()
}

function renderFormats() {
	const progress = formatDeck.progress
	document.getElementById('formatCounter').textContent = progress ? `${progress.done} / ${progress.target} labelled` : ''
	const container = document.getElementById('formatCard')
	const card = formatDeck.queue[0]
	if (!card) {
		container.replaceChildren(el('div', { className: 'empty', textContent: 'No more shows to label. Rate or watch more shows to add some.' }))
		return
	}
	if (formatDeck.queue.length < FORMAT_REFILL_BELOW) fetchFormats()

	const [media, player] = mediaControls(card)
	container.replaceChildren(el('article', { className: 'title-card title-card--hero compact' }, [
		el('img', { className: 'title-card-poster', src: card.poster, alt: '' }),
		el('div', { className: 'title-card-body' }, [
			progress ? el('div', { className: 'progress' }, [el('div', { style: `width: ${Math.min(100, (100 * progress.done) / progress.target)}%` })]) : '',
			el('h2', { className: 'title-card-title', textContent: card.name }),
			el('div', { className: 'title-card-meta', textContent: [card.year, 'Show'].filter(Boolean).join(' · ') }),
			el('p', { className: 'title-card-overview', textContent: card.overview }),
			media,
			player,
			el('div', { className: 'verdict-label eyebrow', textContent: 'Can you start on any episode?' }),
			el('div', { className: 'verdicts formats' }, FORMAT_ANSWERS.map((answer) =>
				el('button', { textContent: answer.label, onclick: () => decideFormat(answer) }))),
			el('div', { className: 'actions' }, [
				el('button', { textContent: 'Skip', onclick: skipFormat }),
				el('button', { textContent: 'Undo', disabled: !formatDeck.undoStack.length, onclick: undoFormat })
			])
		])
	]))
}

function decideFormat(answer) {
	const card = formatDeck.queue.shift()
	if (!card) return
	saveFormat(card.id, answer.format)
	formatDeck.handled.add(card.id)
	formatDeck.undoStack.push({ card, format: answer.format })
	if (formatDeck.progress && answer.format !== 'unsure') formatDeck.progress.done += 1
	renderFormats()
}

function skipFormat() {
	const card = formatDeck.queue.shift()
	if (!card) return
	formatDeck.handled.add(card.id)
	renderFormats()
}

function undoFormat() {
	const last = formatDeck.undoStack.pop()
	if (!last) return
	saveFormat(last.card.id, null)
	formatDeck.handled.delete(last.card.id)
	formatDeck.queue.unshift(last.card)
	if (formatDeck.progress && last.format !== 'unsure') formatDeck.progress.done -= 1
	renderFormats()
}

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'formats' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	const key = event.key.toLowerCase()
	const answer = FORMAT_ANSWERS.find((option) => option.key === key)
	if (answer) decideFormat(answer)
	else if (key === 's') skipFormat()
	else if (key === 'z' || key === 'backspace') undoFormat()
	else return
	event.preventDefault()
})
