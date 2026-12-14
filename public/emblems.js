// Content warning emblems, one per level of the sexual assault topic:
// a red octagon (rape or explicit assault on screen), an orange triangle
// (sexual assault), and a yellow dashed circle (implied or mentioned).
// The shapes differ, so the emblems do not depend on color alone.
// The pages load this file before media.js (styles: `.emblem` in app.css); the
// server (lib/poster.js) requires it to draw the same emblem on Stremio posters.

const EMBLEMS = {
	rape: {
		name: 'Rape',
		label: 'Rape',
		shape: '<path d="M7.6 1h8.8L23 7.6v8.8L16.4 23H7.6L1 16.4V7.6z" fill="#c62828" stroke="#fff" stroke-width="1.5"/>',
		mark: '#fff'
	},
	sexual_assault: {
		name: 'Sexual assault',
		label: 'Sexual assault',
		shape: '<path d="M12 1.5 23 22H1z" fill="#ef6c00" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/>',
		mark: '#1a1a1a'
	},
	implied: {
		name: 'Implied',
		label: 'Implied or mentioned rape or sexual assault',
		shape: '<circle cx="12" cy="12" r="10.5" fill="#fbc02d" stroke="#fff" stroke-width="1.5" stroke-dasharray="3 2"/>',
		mark: '#1a1a1a'
	}
}

// An exclamation mark for the octagon and the triangle, three dots for "implied".
function emblemMark(level) {
	const { mark } = EMBLEMS[level]
	if (level === 'implied') return [7, 12, 17].map((cx) => `<circle cx="${cx}" cy="12" r="1.8" fill="${mark}"/>`).join('')
	const top = level === 'rape' ? 6 : 8.5
	return `<rect x="10.6" y="${top}" width="2.8" height="${17 - top - 2.5}" rx="1.2" fill="${mark}"/><circle cx="12" cy="18.6" r="1.6" fill="${mark}"/>`
}

function emblemSvg(level, size = 18) {
	return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true">${EMBLEMS[level].shape}${emblemMark(level)}</svg>`
}

// The warning's level, or `sexual_assault` for a warning from before the levels existed.
function warningLevel(warning) {
	return EMBLEMS[warning.level] ? warning.level : 'sexual_assault'
}

// "Rape: TMDB keyword: rape; 11 of 12 DDD voters; severity votes: explicit 6"
function emblemTitle(warning) {
	return `${EMBLEMS[warningLevel(warning)].label}: ${warning.source}`
}

if (typeof module !== 'undefined') module.exports = { EMBLEMS, emblemSvg, emblemTitle, warningLevel }

// A badge with the level's emblem and name; the label and the source are the tooltip and the accessible name.
// With `url` (DDD), the badge links to the DDD page of the title.
function emblem(warning) {
	const level = warningLevel(warning)
	const node = document.createElement(warning.url ? 'a' : 'span')
	// Red for a confirmed warning, amber for an implied one (app.css).
	node.className = `badge ${level === 'implied' ? 'badge-caution' : 'badge-warning'} emblem emblem-${level}`
	node.title = emblemTitle(warning)
	node.setAttribute('aria-label', node.title)
	if (warning.url) Object.assign(node, { href: warning.url, target: '_blank', rel: 'noopener' })
	else node.setAttribute('role', 'img')
	node.innerHTML = emblemSvg(level) + `<span aria-hidden="true">${EMBLEMS[level].name}</span>`
	return node
}

const LABEL_CHOICES = [['', 'Automatic (UCM, DDD and TMDB)'], ['rape', 'Rape'], ['sexual_assault', 'Sexual assault'], ['implied', 'Implied'], ['none', 'No warning']]

function labelProfile(profile) {
	if (typeof profile === 'function') profile = profile()
	if (Array.isArray(profile)) return profile.length === 1 ? profile[0] : 'household'
	return profile || 'household'
}

// A select that sets the household label of a title (POST /api/warnings), which replaces the
// UCM, DDD and TMDB warnings everywhere, Stremio posters included. `onSaved` runs after the save.
function labelPicker(card, onSaved, profile = 'household') {
	const select = document.createElement('select')
	select.setAttribute('aria-label', `Warning label for ${card.name}`)
	for (const [value, text] of LABEL_CHOICES) select.append(new Option(text, value, false, value === (card.label || '')))
	const error = document.createElement('span')
	error.className = 'label-error'
	error.setAttribute('role', 'status')
	const previous = card.label || ''
	select.onchange = async () => {
		select.disabled = true
		error.textContent = ''
		try {
			const res = await fetch('/api/warnings', {
				method: 'POST',
				headers: { 'content-type': 'application/json' },
				body: JSON.stringify({ id: card.id, level: select.value || null, profile: labelProfile(profile) })
			})
			let data = {}
			const text = await res.text()
			try { data = text ? JSON.parse(text) : {} } catch { data = {} }
			if (!res.ok) throw new Error(data.error || res.statusText)
			onSaved()
		} catch (err) {
			select.disabled = false
			select.value = previous
			error.textContent = `Could not save the label: ${err.message}`
		}
	}
	const node = document.createElement('label')
	node.className = 'label-picker'
	node.append(Object.assign(document.createElement('span'), { textContent: 'Warning label' }), select, error)
	return node
}
