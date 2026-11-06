// The detail panel: the poster, overview and links of one title, and a
// "Similar to this" row from the engine (/api/similar). A similar title opens
// its own detail on top; Back (the browser's, Escape, or the panel's button)
// returns to the previous one. It uses el() from the page and cardChips() and
// mediaControls() from media.js.
//
// The page's <main> is hidden while the panel is open, so the D-pad and the
// page's keyboard shortcuts cannot reach the cards behind it.

document.head.append(Object.assign(document.createElement('style'), {
	textContent: `
		.detail-link { display: block; flex-shrink: 0; align-self: flex-start; }
		.detail-name { cursor: pointer; }
		#detail { max-width: 760px; margin: 0 auto; }
		#detail[hidden] { display: none; }
		#detail .bar { display: flex; gap: 8px; margin-bottom: 12px; }
		#detail .bar .close { margin-left: auto; }
		#detail .head { display: flex; gap: 14px; align-items: flex-start; }
		#detail .head img { width: 140px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 8px; background: var(--raised); flex-shrink: 0; }
		#detail .head .info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 6px; }
		#detail .name { font-size: 20px; font-weight: 600; }
		#detail .meta, #detail .note { font-size: 13px; color: var(--muted); }
		#detail .overview { font-size: 14px; line-height: 1.4; margin: 0; }
		#detail .stremio { color: var(--accent); font-size: 13px; }
		#detail h2 { font-size: 12px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--faint); margin: 20px 0 8px; font-weight: 600; }
		#detail .similar { display: flex; gap: 10px; overflow-x: auto; padding-bottom: 8px; }
		#detail .tile { flex: 0 0 110px; color: var(--text); text-decoration: none; font-size: 12px; }
		#detail .tile img { width: 110px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 6px; background: var(--raised); display: block; margin-bottom: 4px; }
		#detail .tile .why { color: var(--faint); }
	`
}))

// `stack` holds the cards opened, the last on top; `responses` keeps each /api/similar answer for going back.
const detail = { stack: [], responses: new Map(), members: [], scrollY: 0, panel: null }

function detailPanel() {
	if (!detail.panel) {
		detail.panel = el('div', { id: 'detail', hidden: true })
		document.querySelector('main').after(detail.panel)
	}
	return detail.panel
}

// Wraps a card's poster in a link that opens the detail panel.
// `members` gives the profiles whose rated and watched titles the similar row leaves out.
function detailLink(card, poster, members) {
	return el('a', {
		className: 'detail-link',
		href: `#${card.id}`,
		title: 'Details and similar titles',
		onclick: (event) => {
			event.preventDefault()
			openDetail(card, members())
		}
	}, [poster])
}

// Makes a title's name open the detail panel too (for mouse and touch; the poster link is the focus stop).
function detailName(node, card, members) {
	node.classList.add('detail-name')
	node.onclick = () => openDetail(card, members())
	return node
}

function openDetail(card, members) {
	if (!detail.stack.length) {
		detail.members = members
		detail.responses.clear()
		detail.scrollY = window.scrollY
		document.querySelector('main').hidden = true
		detailPanel().hidden = false
	}
	detail.stack.push(card)
	history.pushState({ detail: detail.stack.length }, '')
	showTop()
}

function showTop() {
	const card = detail.stack.at(-1)
	window.scrollTo(0, 0)
	renderDetail(card, detail.responses.get(card.id) || null)
	if (!detail.responses.has(card.id)) loadDetail(card)
}

function closeDetail() {
	detail.stack = []
	detailPanel().hidden = true
	detailPanel().replaceChildren()
	document.querySelector('main').hidden = false
	window.scrollTo(0, detail.scrollY)
}

async function loadDetail(card) {
	const params = new URLSearchParams({ id: card.id, members: detail.members.join(',') })
	try {
		const res = await fetch(`/api/similar?${params}`)
		const data = await res.json()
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

function similarTile(card) {
	const warning = card.warnings?.length ? '⚠ ' : ''
	return el('a', {
		className: 'tile',
		href: `#${card.id}`,
		title: [card.link, ...(card.warnings || []).map((item) => `Warning: ${item.topic}`)].filter(Boolean).join(' · '),
		onclick: (event) => {
			event.preventDefault()
			openDetail(card, detail.members)
		}
	}, [
		el('img', { src: card.poster, alt: '', loading: 'lazy' }),
		el('div', { textContent: `${warning}${card.name}` }),
		el('div', { className: 'why', textContent: [card.year, card.link].filter(Boolean).join(' · ') })
	])
}

// `data` is null while loading, else the /api/similar response or { error }.
function renderDetail(opened, data) {
	const card = data?.title ? { ...opened, ...data.title } : opened
	const [media, player] = data?.title ? mediaControls(data.title) : [null, null]
	const kind = card.kind || card.type
	let similar
	if (!data) similar = el('div', { className: 'note', textContent: 'Finding similar titles…' })
	else if (data.error) similar = el('div', { className: 'note', textContent: `Could not load similar titles: ${data.error}` })
	else if (!data.title) similar = el('div', { className: 'note', textContent: 'This title is not in the engine, so it has no similar titles.' })
	else if (!data.similar.length) similar = el('div', { className: 'note', textContent: 'Nothing similar that you have not seen.' })
	else similar = el('div', { className: 'similar' }, data.similar.map(similarTile))

	detailPanel().replaceChildren(
		el('div', { className: 'bar' }, [
			...(detail.stack.length > 1 ? [el('button', { textContent: '← Back', onclick: () => history.back() })] : []),
			el('button', { className: 'close', textContent: '✕ Close', onclick: () => history.go(-detail.stack.length) })
		]),
		el('div', { className: 'head' }, [
			el('img', { src: card.poster || `https://images.metahub.space/poster/medium/${card.id}/img`, alt: '' }),
			el('div', { className: 'info' }, [
				el('div', { className: 'name', textContent: card.name }),
				el('div', { className: 'meta', textContent: detailMeta(card) }),
				cardChips(card),
				el('p', { className: 'overview', textContent: card.overview || '' }),
				...(media ? [media] : []),
				el('a', { className: 'stremio', href: `stremio:///detail/${kind}/${card.id}`, textContent: 'Open in Stremio' })
			])
		]),
		...(player ? [player] : []),
		el('h2', { textContent: 'Similar to this' }),
		similar
	)
}

window.addEventListener('popstate', () => {
	if (!detail.stack.length) return
	const depth = history.state?.detail || 0
	detail.stack = detail.stack.slice(0, depth)
	if (depth) showTop()
	else closeDetail()
})

// Capture phase: while the panel is open, page shortcuts do not see keys. Escape goes back.
document.addEventListener('keydown', (event) => {
	if (!detail.stack.length) return
	event.stopPropagation()
	if (event.key === 'Escape') history.back()
}, true)
