// The content check page (/check): search any title by name and show its
// content warnings from TMDB keywords, Unconsenting Media and Does The Dog Die
// votes (emblems.js).
// The TMDB answer shows first; titles without cached DDD votes are then looked
// up in a second request. The query is kept in the URL (?q=), so a check can
// be reloaded or shared.

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

function setStatus(message, error = false, retry = null) {
	const status = document.getElementById('status')
	status.classList.toggle('error', error)
	if (!message) {
		status.replaceChildren()
		return
	}
	const text = el('span', { className: 'status-text', textContent: message })
	if (retry) {
		const button = el('button', { className: 'btn-sm', type: 'button', textContent: 'Retry', onclick: retry })
		status.replaceChildren(text, button)
	} else status.replaceChildren(text)
}

async function responseJson(res) {
	const text = await res.text()
	let data = {}
	try { data = text ? JSON.parse(text) : {} } catch { data = {} }
	if (!res.ok) throw new Error(data.error || res.statusText)
	return data
}

function externalLink(href, label) {
	const link = el('a', { href, target: '_blank', rel: 'noopener', textContent: `${label} ↗` })
	link.setAttribute('aria-label', `${label} (opens in a new tab)`)
	return link
}

function setResultCount(count) {
	const node = document.getElementById('resultCount')
	if (node) node.textContent = count === null ? '' : `${count} result${count === 1 ? '' : 's'}.`
}

// "DDD: 11 yes, 1 no" with a link to the title's DDD page, or why there are no votes.
function dddLine(result, pending) {
	if (!result.id) return ''
	const ddd = result.ddd
	if (!ddd) return el('div', { className: 'source', textContent: pending ? 'Checking Does The Dog Die…' : 'Does The Dog Die: not checked.' })
	if (!ddd.found) return el('div', { className: 'source', textContent: 'Not on Does The Dog Die.' })
	return el('div', { className: 'source' }, [
		`Does The Dog Die, "Is someone sexually assaulted?": ${ddd.yes} yes, ${ddd.no} no. `,
		externalLink(ddd.url, 'DDD page')
	])
}

// The Unconsenting Media flags with a link to the entry, or that there is no entry.
function ucmLine(result) {
	if (!result.id || !result.ucm) return ''
	if (!result.ucm.found) return el('div', { className: 'source', textContent: 'Not on Unconsenting Media.' })
	return el('div', { className: 'source' }, [
		`${result.ucm.flags}. `,
		externalLink(result.ucm.url, 'Unconsenting Media page')
	])
}

function verdict(result, pending) {
	if (result.warnings.length) {
		return el('div', { className: 'verdict flagged' }, [
			...result.warnings.map((warning) => el('div', { className: 'verdict-warning' }, [
				emblem(warning),
				el('span', { className: 'source', textContent: emblemTitle(warning) })
			])),
			ucmLine(result),
			dddLine(result, pending)
		])
	}
	const text = result.keywordsChecked === null
		? 'Not checked: TMDB did not answer. Search again.'
		: result.keywordsChecked === 0
			? 'Unknown: TMDB has no keywords for this title.'
			: `No flag in ${result.keywordsChecked} TMDB keywords.`
	return el('div', { className: 'verdict clear' }, [text, ucmLine(result), dddLine(result, pending)])
}

function resultCard(result, pending) {
	const poster = result.poster
		? el('img', { className: 'title-card-poster', src: result.poster, alt: '', loading: 'lazy' })
		: el('div', { className: 'title-card-poster' })
	const meta = [result.year, result.type === 'series' ? 'Series' : 'Movie'].filter(Boolean).join(' · ')
	const links = result.links
		? el('div', { className: 'links' }, [
			externalLink(result.links.imdb, 'IMDb'),
			externalLink(result.links.rottenTomatoes, 'Rotten Tomatoes')
		])
		: ''
	const article = el('article', { className: 'title-card title-card--row result' }, [
		poster,
		el('div', { className: 'title-card-body' }, [
			el('h2', { className: 'title-card-title', textContent: result.name }),
			el('div', { className: 'title-card-meta', textContent: meta }),
			verdict(result, pending),
			result.id ? labelPicker(result, refreshResults, 'household') : '',
			el('p', { className: 'title-card-overview', textContent: result.overview }),
			links
		])
	])
	article.dataset.tmdbId = String(result.tmdbId)
	return article
}

let searchToken = 0

async function search(query) {
	const token = ++searchToken
	const list = document.getElementById('results')
	list.replaceChildren(el('div', { className: 'empty loading', textContent: 'Checking…' }))
	setStatus('')
	history.replaceState(null, '', `?q=${encodeURIComponent(query)}`)
	try {
		lastQuery = query
		const res = await fetch(`/api/check?q=${encodeURIComponent(query)}`)
		const data = await responseJson(res)
		if (token !== searchToken) return
		setStatus(data.results.length ? '' : 'No movie or show with that name on TMDB.')
		const pending = data.dddEnabled && data.results.some((result) => result.id && !result.ddd)
		list.replaceChildren(...data.results.map((result) => resultCard(result, pending)))
		setResultCount(data.results.length)
		if (pending) {
			const retry = () => retryDdd(query, list, token)
			try {
				await lookUpDdd(query, list, token)
			} catch (err) {
				if (token === searchToken) setStatus(`DDD lookup failed: ${err.message}`, true, retry)
			}
		}
	} catch (err) {
		if (token !== searchToken) return
		list.replaceChildren()
		setResultCount(null)
		setStatus(`Search failed: ${err.message}`, true)
	}
}

// The second request: the server fetches the missing DDD votes (a few seconds per title).
async function lookUpDdd(query, list, token) {
	const res = await fetch(`/api/check?q=${encodeURIComponent(query)}&ddd=1`)
	const data = await responseJson(res)
	if (token === searchToken) {
		list.replaceChildren(...data.results.map((result) => resultCard(result, false)))
		setResultCount(data.results.length)
	}
}

async function retryDdd(query, list, token) {
	setStatus('Checking Does The Dog Die…')
	try {
		await lookUpDdd(query, list, token)
		setStatus('')
	} catch (err) {
		if (token === searchToken) setStatus(`DDD lookup failed: ${err.message}`, true, () => retryDdd(query, list, token))
	}
}

let lastQuery = ''

async function refreshResults() {
	const token = searchToken
	const query = lastQuery
	const focused = document.activeElement
	try {
		const res = await fetch(`/api/check?q=${encodeURIComponent(query)}&ddd=1`)
		const data = await responseJson(res)
		if (token !== searchToken) return
		const list = document.getElementById('results')
		for (const result of data.results) {
			const old = [...list.children].find((node) => node.dataset?.tmdbId === String(result.tmdbId))
			if (!old) continue
			const next = resultCard(result, false)
			const hadFocus = old.contains(focused)
			old.replaceWith(next)
			if (hadFocus) next.querySelector('select')?.focus({ preventScroll: true })
		}
		setResultCount(data.results.length)
	} catch (err) {
		if (token === searchToken) setStatus(`Could not refresh results: ${err.message}`, true)
	}
}

const input = document.getElementById('q')
document.getElementById('search').onsubmit = (event) => {
	event.preventDefault()
	const query = input.value.trim()
	if (query) search(query)
}

const initial = new URLSearchParams(location.search).get('q')
if (initial) {
	input.value = initial
	search(initial)
} else {
	input.focus()
}
