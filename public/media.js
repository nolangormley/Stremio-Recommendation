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
		.vibes { display: flex; flex-wrap: wrap; gap: 6px; }
		.vibes:empty { display: none; }
		.vibe { font-size: 12px; color: var(--muted); border: 1px solid var(--border); border-radius: 999px; padding: 2px 10px; }
		.warning { font-size: 12px; color: #e8a0ab; border: 1px solid #b5485a; border-radius: 999px; padding: 2px 10px; }
		.format { font-size: 12px; color: var(--text); border: 1px solid var(--accent); border-radius: 999px; padding: 2px 10px; }
	`
}))

const FORMAT_CHIPS = {
	drop_in: { label: 'Drop-in', title: 'Start from any episode' },
	in_order: { label: 'In order', title: 'Watch from the first episode' },
	anthology: { label: 'In order per season', title: 'Each season is its own story' }
}

// Content warnings first, then the series format, then mood words, as small chips; nothing when the title has none.
function cardChips(card) {
	const format = FORMAT_CHIPS[card.format]
	return el('div', { className: 'vibes' }, [
		...(card.warnings || []).map((warning) => el('span', { className: 'warning', textContent: `⚠ ${warning.topic}`, title: warning.source })),
		...(format ? [el('span', { className: 'format', textContent: format.label, title: format.title })] : []),
		...(card.vibes || []).map((vibe) => el('span', { className: 'vibe', textContent: vibe }))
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
