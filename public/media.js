// Shared by the pages that show recommendations: a trailer player and
// external links. It uses el() from the page that loads it.
//
// The YouTube player loads only when the trailer is opened, so a page of
// cards stays light on a phone.

document.head.append(Object.assign(document.createElement('style'), {
	textContent: `
		.media-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 13px; }
		.media-row a { color: var(--accent); text-decoration: none; }
		.media-row button { font-size: 13px; padding: 4px 10px; }
		.trailer { width: 100%; aspect-ratio: 16 / 9; border-radius: 8px; overflow: hidden; background: #000; }
		.trailer iframe { width: 100%; height: 100%; border: 0; }
		.trailer[hidden] { display: none; }
	`
}))

// Returns [controls, player]. The player is empty and hidden until the first open.
function mediaControls(card) {
	const player = el('div', { className: 'trailer', hidden: true })
	const controls = [
		el('a', { href: card.links.rottenTomatoes, target: '_blank', rel: 'noopener', textContent: 'Rotten Tomatoes ↗' }),
		el('a', { href: card.links.imdb, target: '_blank', rel: 'noopener', textContent: 'IMDb ↗' })
	]
	if (card.trailer) {
		const button = el('button', { textContent: '▶ Trailer' })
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
