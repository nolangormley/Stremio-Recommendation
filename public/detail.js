// The detail panel: a <dialog class="modal"> with the poster, overview and
// links of one title, and a "Similar to this" grid from the engine
// (/api/similar). A similar title opens in the same panel, on top of a stack;
// Back (the browser's or the remote's, Escape, or the panel's button)
// returns to the previous title and closes the panel after the first.
// It uses el() from the page and cardChips() and mediaControls() from media.js.

// `stack` holds the cards opened, the last on top; `responses` keeps each /api/similar answer for going back.
const detail = { stack: [], responses: new Map(), members: [], dialog: null, navigating: false }
// Keys that a TV remote or a browser sends for Back.
const BACK_KEYS = ['GoBack', 'BrowserBack']

function detailDialog() {
	if (!detail.dialog) {
		detail.dialog = el('dialog', { className: 'modal' })
		detail.dialog.setAttribute('aria-labelledby', 'detailTitle')
		// Escape cancels the dialog; go back one title instead of closing all of them.
		detail.dialog.addEventListener('cancel', (event) => {
			event.preventDefault()
			if (detail.navigating || !detail.stack.length) return
			detail.navigating = true
			history.back()
		})
		document.body.append(detail.dialog)
	}
	return detail.dialog
}

// Makes a poster or title open the detail panel. `members` gives the profiles whose
// rated and watched titles the similar grid leaves out. With `focus` false, the node
// only reacts to a click, so a card has one D-pad stop for it.
function detailTrigger(node, card, members, { focus = true } = {}) {
	node.classList.add('detail-trigger')
	node.title = 'Details and similar titles'
	node.onclick = () => openDetail(card, members())
	if (focus) {
		node.tabIndex = 0
		node.setAttribute('role', 'button')
		node.setAttribute('aria-label', `Details for ${card.name}`)
		node.onkeydown = (event) => {
			if (event.key === 'Enter' || event.key === ' ') {
				event.preventDefault()
				openDetail(card, members())
			}
		}
	}
	return node
}

function openDetail(card, members) {
	if (!detail.stack.length) {
		detail.members = members
		detail.responses.clear()
	}
	detail.stack.push(card)
	history.pushState({ detail: detail.stack.length }, '')
	if (!detailDialog().open) detailDialog().showModal()
	showTop()
}

function focusDetailTitle() {
	const title = document.getElementById('detailTitle')
	if (title) title.focus({ preventScroll: true })
}

function showTop() {
	const card = detail.stack.at(-1)
	renderDetail(card, detail.responses.get(card.id) || null)
	detailDialog().scrollTop = 0
	focusDetailTitle()
	if (!detail.responses.has(card.id)) loadDetail(card)
}

async function loadDetail(card) {
	const params = new URLSearchParams({ id: card.id, members: detail.members.join(',') })
	try {
		const res = await fetch(`/api/similar?${params}`)
		const text = await res.text()
		let data = {}
		try { data = text ? JSON.parse(text) : {} } catch { data = {} }
		if (!res.ok) throw new Error(data.error || res.statusText)
		detail.responses.set(card.id, data)
		if (detail.stack.at(-1) === card) renderDetail(card, data)
	} catch (err) {
		if (detail.stack.at(-1) === card) renderDetail(card, { error: err.message })
	}
}

function detailMeta(card) {
	const runtime = card.runtime && card.kind === 'movie' ? `${Math.floor(card.runtime / 60)}h ${card.runtime % 60}m` : null
	const kind = (card.kind || card.type) === 'series' ? 'Show' : 'Movie'
	return [card.year, kind, runtime, card.rating ? `IMDb ${card.rating}` : null, (card.genres || []).join(', ')].filter(Boolean).join(' · ')
}

// A flagged tile shows the warning emblem (emblems.js) in front of the name; the tile is a button, so the emblem is not a link.
function tileEmblem(warning) {
	const node = el('span', { className: 'emblem', title: emblemTitle(warning) })
	node.setAttribute('role', 'img')
	node.setAttribute('aria-label', emblemTitle(warning))
	node.innerHTML = emblemSvg(warningLevel(warning))
	return node
}

function similarTile(card) {
	const warnings = card.warnings || []
	return el('button', {
		className: 'title-tile',
		title: [card.link, ...warnings.map(emblemTitle)].filter(Boolean).join(' · '),
		onclick: () => openDetail(card, detail.members)
	}, [
		el('img', { src: card.poster, alt: '', loading: 'lazy' }),
		el('span', { className: 'title-tile-name' }, [...warnings.map(tileEmblem), card.name]),
		el('span', { className: 'title-tile-meta', textContent: [card.year, card.link].filter(Boolean).join(' · ') })
	])
}

function similarSection(data) {
	if (!data) return el('div', { className: 'empty loading', textContent: 'Finding similar titles…' })
	if (data.error) return el('div', { className: 'empty', textContent: `Could not load similar titles: ${data.error}` })
	if (!data.title) return el('div', { className: 'empty', textContent: 'This title is not in the engine, so it has no similar titles.' })
	if (!data.similar.length) return el('div', { className: 'empty', textContent: 'Nothing similar that you have not seen.' })
	return el('div', { className: 'title-grid' }, data.similar.map(similarTile))
}

// `data` is null while loading, else the /api/similar response or { error }.
function renderDetail(opened, data) {
	const card = data?.title ? { ...opened, ...data.title, overview: data.title.overview || opened.overview } : opened
	const [media, player] = card.links ? mediaControls(card) : [null, null]
	const kind = card.kind || card.type
	detailDialog().replaceChildren(
		el('div', { className: 'modal-head' }, [
			...(detail.stack.length > 1 ? [el('button', { className: 'btn-ghost btn-sm', textContent: '← Back', onclick: () => history.back() })] : []),
			el('h2', { className: 'modal-title', id: 'detailTitle', tabIndex: -1, textContent: card.name }),
			(() => {
				const close = el('button', { className: 'modal-close btn-ghost btn-sm', textContent: '✕', onclick: () => history.go(-detail.stack.length) })
				close.setAttribute('aria-label', 'Close')
				return close
			})()
		]),
		el('div', { className: 'modal-body' }, [
			el('div', { className: 'detail' }, [
				el('img', { className: 'detail-poster', src: card.poster || `https://images.metahub.space/poster/medium/${card.id}/img`, alt: '' }),
				el('div', { className: 'detail-body' }, [
					el('div', { className: 'title-card-meta', textContent: detailMeta(card) }),
					cardChips(card),
					// A new label reloads the title, so the badges show it.
					labelPicker(card, () => {
						detail.responses.delete(opened.id)
						loadDetail(opened)
					}, detail.members),
					el('p', { textContent: card.overview || '' }),
					...(media ? [media, player] : []),
					el('a', { href: `stremio:///detail/${kind}/${card.id}`, textContent: 'Open in Stremio' })
				])
			]),
			el('section', { className: 'stack' }, [el('h3', { className: 'eyebrow', textContent: 'Similar to this' }), similarSection(data)])
		])
	)
}

window.addEventListener('popstate', () => {
	detail.navigating = false
	if (!detail.stack.length) return
	detail.stack = detail.stack.slice(0, history.state?.detail || 0)
	if (detail.stack.length) showTop()
	else detailDialog().close()
})

// Capture phase: while the panel is open, page shortcuts do not see keys. A remote's Back key goes back.
document.addEventListener('keydown', (event) => {
	if (!detail.stack.length) return
	event.stopPropagation()
	if (BACK_KEYS.includes(event.key)) {
		event.preventDefault()
		history.back()
	}
}, true)
