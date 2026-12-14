// The /live page: answer a few questions, get picks, react to them.
// A reaction retunes the next picks at once. For a single person, a
// thumbs-up is saved as "want to watch" and a thumbs-down as a mild "pass"
// (not tonight). A household session saves nothing to either profile.

const PICKS_SHOWN = 3
const RETRIES = 10
const THIS_YEAR = new Date().getFullYear()
const KINDS = [
	{ label: 'Any', value: null },
	{ label: 'Movie', value: 'movie' },
	{ label: 'Show', value: 'series' },
	{ label: 'Drop-in show', value: 'dropin' }
]
const ERAS = [
	{ label: 'Any time' },
	{ label: 'Last 3 years', min: THIS_YEAR - 2 },
	{ label: '2010s and later', min: 2010 },
	{ label: '2000s', min: 2000, max: 2009 },
	{ label: '1990s', min: 1990, max: 1999 },
	{ label: 'Before 1990', max: 1989 }
]
const RUNTIMES = [
	{ label: 'Any length', value: null },
	{ label: 'Under 1h45', value: 105 },
	{ label: 'Under 2h15', value: 135 }
]

const saved = loadSaved()
const state = {
	members: new Set(saved.members || []),
	kind: saved.kind ?? null,
	genres: new Set(saved.genres || []),
	vibes: new Set(saved.vibes || []),
	era: saved.era ?? 0,
	runtime: saved.runtime ?? 0,
	genresExpanded: false,
	session: {},
	shown: [],
	slots: [],
	history: [],
	reacting: new Set(),
	epoch: 0
}

function loadSaved() {
	try { return JSON.parse(localStorage.getItem('live-filters')) || {} } catch { return {} }
}

function save() {
	const { members, kind, genres, vibes, era, runtime } = state
	try {
		localStorage.setItem('live-filters', JSON.stringify({ members: [...members], kind, genres: [...genres], vibes: [...vibes], era, runtime }))
	} catch {}
}

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

function setStatus(message, { error = false, undo = null } = {}) {
	const status = document.getElementById('status')
	status.classList.toggle('error', error)
	status.replaceChildren(message, ...(undo ? [el('button', { textContent: 'Undo', onclick: undo })] : []))
}

async function api(path, body) {
	const res = await fetch(path, body === undefined ? {} : {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	})
	const data = await res.json()
	if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status })
	return data
}

// The live engine needs a few seconds after a restart; retry while it reports 503.
async function withRetry(call) {
	for (let attempt = 0; ; attempt++) {
		try {
			return await call()
		} catch (err) {
			if (err.status !== 503 || attempt >= RETRIES) throw err
			setStatus('The engine is waking up…')
			await new Promise((resolve) => setTimeout(resolve, 2000))
		}
	}
}

// Questions

function chips(containerId, options, isActive, onPick) {
	document.getElementById(containerId).replaceChildren(...options.map((option, index) => el('button', {
		textContent: option.label,
		className: isActive(option, index) ? 'active' : '',
		onclick: () => {
			onPick(option, index)
			save()
			renderQuestions()
		}
	})))
}

function renderQuestions(profiles = state.profiles, genres = state.genreNames, vibes = state.vibeNames) {
	state.profiles = profiles
	state.genreNames = genres
	state.vibeNames = vibes
	chips('members', profiles.map((name) => ({ label: name, value: name })), (option) => state.members.has(option.value), (option) => {
		if (state.members.has(option.value)) state.members.delete(option.value)
		else state.members.add(option.value)
	})
	chips('kind', KINDS, (option) => option.value === state.kind, (option) => { state.kind = option.value })
	const { shown, hidden, hasMore } = visibleGenres(genres, state.genres, state.genresExpanded)
	const toggle = hasMore ? [{ label: hidden ? `More genres (${hidden})` : 'Fewer genres', more: true }] : []
	chips('genres', [...shown.map((name) => ({ label: name, value: name })), ...toggle], (option) => state.genres.has(option.value), (option) => {
		if (option.more) state.genresExpanded = !state.genresExpanded
		else if (state.genres.has(option.value)) state.genres.delete(option.value)
		else state.genres.add(option.value)
	})
	document.getElementById('vibeQuestion').hidden = !vibes.length
	chips('vibes', vibes.map((name) => ({ label: name, value: name })), (option) => state.vibes.has(option.value), (option) => {
		if (state.vibes.has(option.value)) state.vibes.delete(option.value)
		else state.vibes.add(option.value)
	})
	chips('era', ERAS, (_, index) => index === state.era, (_, index) => { state.era = index })
	chips('runtime', RUNTIMES, (_, index) => index === state.runtime, (_, index) => { state.runtime = index })
	document.getElementById('runtimeQuestion').hidden = state.kind === 'series' || state.kind === 'dropin'
	document.getElementById('go').disabled = !state.members.size
}

// Picks

function requestBody(count) {
	const era = ERAS[state.era]
	return {
		members: [...state.members],
		kind: state.kind,
		genres: [...state.genres],
		vibes: [...state.vibes],
		yearMin: era.min ?? null,
		yearMax: era.max ?? null,
		maxRuntime: state.kind === 'series' || state.kind === 'dropin' ? null : RUNTIMES[state.runtime].value,
		session: state.session,
		shown: state.shown,
		screen: state.slots.filter(Boolean).map((pick) => pick.id),
		count
	}
}

async function fetchPicks(count) {
	const { picks } = await withRetry(() => api('/api/live', requestBody(count)))
	state.shown.push(...picks.map((pick) => pick.id))
	return picks
}

async function showPicks() {
	const epoch = ++state.epoch
	document.getElementById('filters').hidden = true
	state.shown = []
	state.slots = []
	state.reacting = new Set()
	state.history = []
	setStatus('')
	document.getElementById('picks').replaceChildren(el('div', { className: 'empty loading', textContent: 'Finding something…' }))
	try {
		const picks = await fetchPicks(PICKS_SHOWN)
		if (epoch !== state.epoch) return
		state.slots = picks
		setStatus(state.slots.length ? '' : 'Nothing matches. Try fewer filters.')
	} catch (err) {
		if (epoch !== state.epoch) return
		state.slots = []
		setStatus(`Could not get picks: ${err.message}`, { error: true })
	}
	renderPicks()
}

function describeWhy(pick) {
	const parts = pick.wanted ? ['On your want list'] : []
	if (pick.becauseTonight.length) parts.push(`Because you liked ${pick.becauseTonight.join(', ')} tonight`)
	if (pick.because.length) {
		const [first, ...rest] = pick.because
		parts.push(`Because you ${pick.becauseWanted ? 'want to watch' : 'liked'} ${[pick.link ? `${first} (${pick.link})` : first, ...rest].join(', ')}`)
	}
	return parts.join(' · ') || 'Popular and well rated, with your filters'
}

function pickCard(pick, slot) {
	const [media, player] = mediaControls(pick)
	const busy = state.reacting.has(slot)
	const runtime = pick.runtime && pick.kind === 'movie' ? `${Math.floor(pick.runtime / 60)}h ${pick.runtime % 60}m` : null
	const meta = [pick.year, pick.kind === 'series' ? 'Show' : 'Movie', runtime, `IMDb ${pick.rating}`, pick.genres.join(', ')]
	return el('article', { className: 'title-card title-card--row pick' }, [
		detailTrigger(el('img', { className: 'title-card-poster', src: pick.poster, alt: '' }), pick, () => [...state.members]),
		el('div', { className: 'title-card-body' }, [
			detailTrigger(el('h2', { className: 'title-card-title', textContent: pick.name }), pick, () => [...state.members], { focus: false }),
			el('div', { className: 'title-card-meta', textContent: meta.filter(Boolean).join(' · ') }),
			el('p', { className: 'title-card-overview', textContent: pick.overview }),
			cardChips(pick),
			el('div', { className: 'why', textContent: describeWhy(pick) }),
			media,
			el('div', { className: 'pick-actions' }, [
				el('button', { textContent: '👍', className: 'high', title: 'More like this', disabled: busy, onclick: () => react(slot, 'up') }),
				el('button', { textContent: '😐', title: 'Not this one', disabled: busy, onclick: () => react(slot, 'neutral') }),
				el('button', { textContent: '👎', className: 'low', title: 'Less like this', disabled: busy, onclick: () => react(slot, 'down') }),
				el('a', { className: 'btn btn-primary', href: `stremio:///detail/${pick.kind}/${pick.id}`, textContent: 'Open in Stremio' })
			])
		]),
		player
	])
}

function renderPicks() {
	const container = document.getElementById('picks')
	const cards = state.slots.map((pick, slot) => (pick ? pickCard(pick, slot) : null)).filter(Boolean)
	container.replaceChildren(...cards)
	if (!cards.length && state.shown.length) container.append(el('div', { className: 'empty', textContent: 'That is everything for these filters.' }))
}

const VERDICT_FOR = { up: 'want', down: 'pass' }
let persistQueue = Promise.resolve()

function persist(id, verdict) {
	if (state.members.size !== 1) return Promise.resolve()
	const [profile] = state.members
	const body = verdict ? { profile, id, verdict } : { profile, id, undo: true }
	const run = persistQueue.then(() => api('/api/ratings', body))
	persistQueue = run.catch(() => {})
	return run
}

async function react(slot, reaction) {
	const pick = state.slots[slot]
	if (!pick || state.reacting.has(slot)) return
	const epoch = state.epoch
	state.reacting.add(slot)
	renderPicks()
	state.session[pick.id] = reaction
	let saveError = null
	const save = VERDICT_FOR[reaction]
		? persist(pick.id, VERDICT_FOR[reaction]).catch((err) => { saveError = err })
		: Promise.resolve()

	let replacement = null
	let pickError = null
	try {
		;[replacement] = await fetchPicks(1)
	} catch (err) {
		pickError = err
	}
	await save
	if (epoch !== state.epoch) {
		state.reacting.delete(slot)
		return
	}
	state.slots[slot] = replacement || null
	state.history.push({ slot, pick, replacement, reaction })
	state.reacting.delete(slot)
	const said = { up: '👍 More like that.', neutral: '😐 Skipped.', down: '👎 Less like that.' }[reaction]
	if (pickError) setStatus(`Could not get more picks: ${pickError.message}`, { error: true })
	else if (saveError) setStatus(`Could not save: ${saveError.message}`, { error: true })
	else setStatus(said, { undo })
	renderPicks()
}

function undo() {
	const last = state.history.pop()
	if (!last) return
	delete state.session[last.pick.id]
	if (VERDICT_FOR[last.reaction]) {
		persist(last.pick.id, null).catch((err) => setStatus(`Could not save: ${err.message}`, { error: true }))
	}
	if (last.replacement) state.shown = state.shown.filter((id) => id !== last.replacement.id)
	state.slots[last.slot] = last.pick
	setStatus('', state.history.length ? { undo } : {})
	renderPicks()
}

document.getElementById('go').onclick = showPicks
document.getElementById('editFilters').onclick = () => {
	document.getElementById('filters').hidden = false
	window.scrollTo({ top: 0, behavior: 'smooth' })
}

withRetry(() => api('/api/live/options'))
	.then(({ profiles, genres, vibes = [] }) => {
		for (const member of state.members) if (!profiles.includes(member)) state.members.delete(member)
		if (!state.members.size && profiles.length === 1) state.members.add(profiles[0])
		for (const vibe of state.vibes) if (!vibes.includes(vibe)) state.vibes.delete(vibe)
		renderQuestions(profiles, genres, vibes)
		setStatus('')
	})
	.catch((err) => setStatus(`Could not load options: ${err.message}`, { error: true }))
