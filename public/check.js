// The content check page (/check): search any title by name and show its
// content warnings from TMDB keywords. The query is kept in the URL (?q=),
// so a check can be reloaded or shared.

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

function setStatus(message, error = false) {
	const status = document.getElementById('status')
	status.classList.toggle('error', error)
	status.textContent = message
}

function verdict(result) {
	if (result.warnings.length) {
		return el('div', { className: 'verdict flagged' }, result.warnings.map((warning) =>
			el('div', {}, [`⚠ ${warning.topic}`, el('span', { className: 'source', textContent: warning.source })])
		))
	}
	const text = result.keywordsChecked === null
		? 'Not checked: TMDB did not answer. Search again.'
		: result.keywordsChecked === 0
			? 'Unknown: TMDB has no keywords for this title.'
			: `No flag in ${result.keywordsChecked} TMDB keywords.`
	return el('div', { className: 'verdict clear', textContent: text })
}

function resultCard(result) {
	const poster = result.poster
		? el('img', { src: result.poster, alt: '', loading: 'lazy' })
		: el('div', { className: 'noposter' })
	const meta = [result.year, result.type === 'series' ? 'Series' : 'Movie'].filter(Boolean).join(' · ')
	const links = result.links
		? el('div', { className: 'links' }, [
			el('a', { href: result.links.imdb, target: '_blank', rel: 'noopener', textContent: 'IMDb ↗' }),
			el('a', { href: result.links.rottenTomatoes, target: '_blank', rel: 'noopener', textContent: 'Rotten Tomatoes ↗' })
		])
		: ''
	return el('div', { className: 'result' }, [
		poster,
		el('div', { className: 'body' }, [
			el('div', { className: 'name', textContent: result.name }),
			el('div', { className: 'meta', textContent: meta }),
			verdict(result),
			el('div', { className: 'overview', textContent: result.overview }),
			links
		])
	])
}

async function search(query) {
	const list = document.getElementById('results')
	list.replaceChildren()
	setStatus('Checking…')
	history.replaceState(null, '', `?q=${encodeURIComponent(query)}`)
	try {
		const res = await fetch(`/api/check?q=${encodeURIComponent(query)}`)
		const data = await res.json()
		if (!res.ok) throw new Error(data.error || res.statusText)
		setStatus(data.results.length ? '' : 'No movie or show with that name on TMDB.')
		list.replaceChildren(...data.results.map(resultCard))
	} catch (err) {
		setStatus(`Search failed: ${err.message}`, true)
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
