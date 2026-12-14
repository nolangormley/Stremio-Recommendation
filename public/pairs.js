// The "which did you like more?" card in Quick-fire: two titles the profile
// gave the same rating. Answers go to /api/comparisons; the engine uses them
// to order titles within one rating level.

function renderPair(container, card, onAnswer) {
	const [first, second] = card.pair
	const option = (title, outcome) => el('button', { className: 'pair-option', onclick: () => onAnswer(outcome) }, [
		el('img', { src: title.poster || `https://images.metahub.space/poster/medium/${title.id}/img`, alt: '' }),
		el('span', { className: 'pair-name', textContent: title.name }),
		el('span', { className: 'pair-meta', textContent: [title.year, title.type === 'series' ? 'Show' : 'Movie'].filter(Boolean).join(' · ') })
	])
	container.replaceChildren(el('article', { className: 'stage stage-pair' }, [
		el('div', { className: 'stage-inner pair-inner' }, [
			el('div', { className: 'stage-eyebrow', textContent: 'Same score from you' }),
			el('h2', { className: 'stage-title', textContent: 'Which did you like more?' }),
			el('div', { className: 'pair' }, [option(first, 'first'), option(second, 'second')]),
			el('div', { className: 'stage-secondary' }, [
				quietButton('About the same', () => onAnswer('tie')),
				quietButton('Skip', () => onAnswer('skip'))
			]),
			pairKeys()
		])
	]))
}

function pairKeys() {
	const hints = [['1', 'left'], ['2', 'right'], ['E', 'about the same'], ['S', 'skip'], ['Z', 'undo']]
	return el('p', { className: 'keys' }, hints.flatMap(([key, label], index) => [
		...(index ? [' · '] : []), el('kbd', { textContent: key }), ` ${label}`
	]))
}
