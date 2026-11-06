// Shared by the pages that show recommendations: a trailer player, external
// links and badges. It uses el() from the page that loads it. The styles are
// in app.css.
//
// The YouTube player loads only when the trailer is opened, so a page of
// cards stays light on a phone.

const FORMAT_CHIPS = {
	drop_in: { label: 'Drop-in', title: 'Start from any episode' },
	in_order: { label: 'In order', title: 'Watch from the first episode' },
	anthology: { label: 'In order per season', title: 'Each season is its own story' }
}

// Content warnings first, then the series format, then mood words, as small chips; nothing when the title has none.
function cardChips(card) {
	const format = FORMAT_CHIPS[card.format]
	return el('div', { className: 'badges' }, [
		...(card.warnings || []).map((warning) => el('span', { className: 'badge badge-warning', textContent: `⚠ ${warning.topic}`, title: warning.source })),
		...(format ? [el('span', { className: 'badge badge-accent', textContent: format.label, title: format.title })] : []),
		...(card.vibes || []).map((vibe) => el('span', { className: 'badge', textContent: vibe }))
	])
}

// Returns [controls, player]. The player is empty and hidden until the first open.
function mediaControls(card) {
	const player = el('div', { className: 'trailer', hidden: true })
	const controls = [
		el('a', { href: card.links.rottenTomatoes, target: '_blank', rel: 'noopener', textContent: 'Rotten Tomatoes ↗' }),
		el('a', { href: card.links.imdb, target: '_blank', rel: 'noopener', textContent: 'IMDb ↗' })
	]
	if (card.trailer) {
		const button = el('button', { className: 'btn-sm', textContent: '▶ Trailer' })
		button.onclick = () => {
			if (!player.firstChild) {
				player.append(el('iframe', {
					src: `https://www.youtube-nocookie.com/embed/${card.trailer}?autoplay=1&rel=0`,
					allow: 'autoplay; encrypted-media; picture-in-picture; fullscreen',
					allowFullscreen: true,
					title: `${card.name} trailer`
				}))
			}
			player.hidden = !player.hidden
			if (player.hidden) player.replaceChildren()
			button.textContent = player.hidden ? '▶ Trailer' : '■ Close trailer'
		}
		controls.unshift(button)
	}
	return [el('div', { className: 'media-row' }, controls), player]
}
