// Shared helpers for the static pages. Loaded before the page scripts.

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

async function readJsonResponse(res, label = 'Request') {
	if (res.ok === false) {
		let detail = ''
		if (typeof res.text === 'function') {
			try {
				const text = await res.text()
				if (text) {
					const data = JSON.parse(text)
					detail = (typeof data.error === 'string' && data.error) || data.error?.message || data.status_message || ''
				}
			} catch {}
		}
		const status = res.status ? ` ${res.status}` : ''
		const suffix = res.statusText ? ` ${res.statusText}` : ''
		throw Object.assign(new Error(detail || `${label} failed:${status}${suffix}`), { status: res.status })
	}
	if (typeof res.text !== 'function') return res.json()
	const text = await res.text()
	if (!text) return {}
	try {
		return JSON.parse(text)
	} catch {
		throw new Error('The server returned an invalid response.')
	}
}

async function api(path, body) {
	const res = await fetch(path, body === undefined ? {} : {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	})
	return readJsonResponse(res)
}

function defaultStorage() {
	return typeof localStorage === 'undefined' ? null : localStorage
}

function loadSaved(key, fallback = null, { parse = true, storage = defaultStorage() } = {}) {
	try {
		const raw = storage?.getItem(key)
		if (raw === null || raw === undefined) return fallback
		return parse ? JSON.parse(raw) : raw
	} catch {
		return fallback
	}
}

function saveSaved(key, value, { storage = defaultStorage() } = {}) {
	try {
		storage?.setItem(key, typeof value === 'string' ? value : JSON.stringify(value))
	} catch {}
}

// Puts a message in the live-region text node and keeps an optional action
// button as a sibling, outside the live region. Hides the bar when both are empty.
function setStatusContent(bar, text, message, { error = false, button = null, undo = null, undoLabel = 'Undo' } = {}) {
	if (!bar || !text) return null
	bar.classList.toggle('error', error)
	bar.querySelectorAll('button').forEach((node) => node.remove())
	text.textContent = message
	const action = button || (undo ? el('button', { textContent: undoLabel, onclick: undo }) : null)
	if (action) bar.append(action)
	bar.hidden = !message && !action
	return action
}

if (typeof module !== 'undefined') {
	module.exports = { el, readJsonResponse, api, loadSaved, saveSaved, setStatusContent }
}
