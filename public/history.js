// The History tab: titles from the Stremio history that the profile has not
// rated, one at a time on the stage. "Barely watched" dismisses a title that
// was only played briefly. It uses state, api(), el(), setStatus() and
// saveJudgement() from rate.js, and renderStage() from stage.js.

const watchHistory = { items: [], undoStack: [], epoch: 0 }

async function loadHistory() {
	const epoch = ++watchHistory.epoch
	const profile = state.profile
	const container = document.getElementById('historyCard')
	stageEmpty(container, 'Loading…', true)
	watchHistory.undoStack = []
	try {
		const items = await api(`/api/watched?${new URLSearchParams({ profile })}`)
		if (epoch !== watchHistory.epoch || profile !== state.profile || state.tab !== 'history') return
		watchHistory.items = items
	} catch (err) {
		if (epoch !== watchHistory.epoch || profile !== state.profile || state.tab !== 'history') return
		watchHistory.items = []
		setStatus(`Could not load history: ${err.message}`, true)
	}
	renderHistory()
}

function renderHistory() {
	const container = document.getElementById('historyCard')
	const left = watchHistory.items.length
	document.getElementById('historyCounter').textContent = left ? `${left} left` : ''
	const item = watchHistory.items[0]
	if (!item) {
		stageEmpty(container, 'All caught up. Nothing left to rate.')
		return
	}
	renderStage(container, {
		// The history API gives small posters.
		card: { ...item, poster: item.poster?.replace('/poster/small/', '/poster/medium/') },
		eyebrow: `Last watched ${item.lastWatched ? new Date(item.lastWatched).toLocaleDateString() : 'at an unknown date'}`,
		controls: ratingStrip((rating) => resolveHistory({ rating }, `Rated ${item.name} ${rating}`), item),
		secondary: [
			quietButton('Barely watched', () => resolveHistory({ dismissed: true }, `${item.name}: barely watched`), 'Played briefly, no rating'),
			quietButton('Skip', skipHistory)
		],
		upNext: watchHistory.items.slice(1)
	})
}

function resolveHistory(judgement, message) {
	const item = watchHistory.items.shift()
	if (!item) return
	saveJudgement(item.id, judgement)
	watchHistory.undoStack.push({ item, saved: true })
	actionToast(message, undoHistory)
	renderHistory()
}

// A skipped title goes to the end of the list.
function skipHistory() {
	const item = watchHistory.items.shift()
	if (!item) return
	watchHistory.items.push(item)
	watchHistory.undoStack.push({ item, saved: false })
	renderHistory()
}

function undoHistory() {
	const last = watchHistory.undoStack.pop()
	if (!last) return
	setStatus('')
	if (last.saved) saveJudgement(last.item.id, { undo: true })
	else watchHistory.items.pop()
	watchHistory.items.unshift(last.item)
	renderHistory()
}

document.addEventListener('keydown', (event) => {
	if (state.tab !== 'history' || !state.profile || event.metaKey || event.ctrlKey || event.altKey) return
	if (shortcutBlocked(event)) return
	const item = watchHistory.items[0]
	const key = event.key.toLowerCase()
	if (/^[0-9]$/.test(key) && item) {
		const rating = key === '0' ? 10 : Number(key)
		resolveHistory({ rating }, `Rated ${item.name} ${rating}`)
	} else if (key === 'd' && item) resolveHistory({ dismissed: true }, `${item.name}: barely watched`)
	else if (key === 's') skipHistory()
	else if (key === 'z' || key === 'backspace') undoHistory()
	else return
	event.preventDefault()
})

document.getElementById('refreshBtn').onclick = async () => {
	const btn = document.getElementById('refreshBtn')
	btn.disabled = true
	setStatus('Rebuilding… about 30 seconds.')

	try {
		await api('/api/refresh', {})
		let current
		do {
			await new Promise((resolve) => setTimeout(resolve, 2000))
			current = await api('/api/refresh-status')
		} while (current.running)

		if (current.errors.length) setStatus(`Rebuild failed: ${current.errors.join('; ')}`, true)
		else setStatus('Done. Recommendations updated. Reopen the Stremio board to see them.')
	} catch (err) {
		setStatus(`Rebuild failed: ${err.message}`, true)
	} finally {
		btn.disabled = false
	}
}
