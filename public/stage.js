// The stage: the full-width title view that every /rate mode uses. The title's
// backdrop fills the stage, the poster and text sit on top of it, the mode's
// answer controls go below the text, and the next titles show as an "Up next"
// strip. It uses el() and state from rate.js and detailTrigger(), cardChips() and
// mediaControls() from detail.js and media.js. The styles are in rate.css.

const RATING_WORDS = ['Awful', 'Bad', 'Poor', 'Weak', 'Okay', 'Decent', 'Good', 'Great', 'Superb', 'Masterpiece']
const UP_NEXT = 4
const TOAST_MS = 5000

// Touch screens rate in two taps: a bucket, then a score in it. A bucket first spreads
// scores more than one 1-10 bar, and the second step has room for an anchor title
// under each score, which a phone cannot show on hover. Remote controls report
// pointer: none, so a TV keeps the bar.
const RATING_BUCKETS = [
	{ label: 'Didn’t like it', hint: 'or quit early', from: 1, to: 4 },
	{ label: 'It was fine', hint: 'finished it', from: 5, to: 7 },
	{ label: 'Loved it', hint: 'a favorite', from: 8, to: 10 }
]
const TWO_TAP = typeof matchMedia === 'function' && matchMedia('(hover: none) and (pointer: coarse)').matches
const REDUCED_MOTION = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

const scoreHue = (score) => Math.round(((score - 1) / 9) * 135)

function backdropUrl(card) {
	return `https://images.metahub.space/background/medium/${card.id}/img`
}

// Loads the poster and backdrop of the next titles, so the stage changes without a blank frame.
function preloadStage(cards) {
	for (const card of cards) {
		if (card.poster) new Image().src = card.poster
		new Image().src = backdropUrl(card)
	}
}

// `controls` are the mode's answer controls; `secondary` are the quiet actions below them.
function renderStage(container, { card, eyebrow, prompt, controls, secondary = [], upNext = [], progress, media = false }) {
	const members = () => [state.profile]
	// The blurred poster shows when the title has no backdrop.
	const backdrop = el('img', { className: 'stage-backdrop', src: backdropUrl(card), alt: '' })
	backdrop.onerror = () => backdrop.remove()
	const [mediaRow, player] = media && card.links ? mediaControls(card) : ['', '']

	const art = el('div', { className: 'stage-art' }, [
		el('img', { className: 'stage-blur', src: card.poster || '', alt: '' }),
		backdrop
	])
	art.setAttribute('aria-hidden', 'true')
	const upNextAside = el('aside', { className: 'stage-next' }, [
		el('div', { className: 'stage-next-label', textContent: 'Up next' }),
		el('div', { className: 'stage-next-row' }, upNext.slice(0, UP_NEXT).map((next) => el('img', { src: next.poster || '', alt: '', title: next.name, loading: 'lazy', onerror() { this.remove() } })))
	])
	upNextAside.setAttribute('aria-label', 'Up next')
	const progressPct = Number.isFinite(progress) ? Math.min(100, Math.max(0, progress)) : 0
	container.replaceChildren(el('article', { className: 'stage' }, [
		art,
		progress != null ? el('div', { className: 'stage-progress' }, [el('div', { style: `width: ${progressPct}%` })]) : '',
		el('div', { className: 'stage-inner' }, [
			detailTrigger(el('img', { className: 'stage-poster', src: card.poster || '', alt: '' }), card, members),
			el('div', { className: 'stage-info' }, [
				eyebrow ? el('div', { className: 'stage-eyebrow', textContent: eyebrow }) : '',
				detailTrigger(el('h2', { className: 'stage-title', textContent: card.name }), card, members, { focus: false }),
				el('div', { className: 'stage-meta', textContent: [card.year, card.type === 'series' ? 'Show' : 'Movie'].filter(Boolean).join(' · ') }),
				cardChips(card),
				card.overview ? el('p', { className: 'stage-overview', textContent: card.overview }) : '',
				mediaRow,
				player,
				prompt ? el('div', { className: 'stage-prompt', textContent: prompt }) : '',
				controls,
				secondary.length ? el('div', { className: 'stage-secondary' }, secondary) : ''
			]),
			upNext.length ? upNextAside : ''
		])
	]))
	preloadStage(upNext.slice(0, 2))
}

// Up to two titles the profile gave this score, of the same type when it has any.
// The title on screen is left out.
function scoreAnchors(card, score) {
	const anchors = state.anchors || {}
	const pick = (type) => (anchors[type]?.[score] || []).filter((anchor) => anchor.id !== card.id)
	const sameType = pick(card.type)
	const list = sameType.length ? sameType : pick(card.type === 'movie' ? 'series' : 'movie')
	return list.slice(0, 2)
}

// Ten joined segments from red to green. Pointing at a segment lights it and the ones
// before it and names the score, so the scale reads as one bar, not ten buttons.
// With a card, it also names titles the profile already gave that score.
function ratingStrip(onRate, card) {
	if (TWO_TAP) return bucketStrip(onRate, card)
	const word = el('div', { className: 'rating-word', textContent: 'Rate it 1 to 10' })
	const anchorLine = el('div', { className: 'rating-anchors' })
	const segments = RATING_WORDS.map((label, index) => el('button', {
		textContent: index + 1,
		title: `${index + 1} · ${label}`,
		style: `--hue: ${scoreHue(index + 1)}`,
		onclick: () => onRate(index + 1)
	}))
	const light = (count) => {
		segments.forEach((segment, index) => segment.classList.toggle('lit', index < count))
		word.textContent = count ? `${count} · ${RATING_WORDS[count - 1]}` : 'Rate it 1 to 10'
		const anchors = count && card ? scoreAnchors(card, count) : []
		anchorLine.textContent = anchors.length
			? `Your other ${count}s: ${anchors.map((anchor) => anchor.name).join(', ')}`
			: ''
	}
	segments.forEach((segment, index) => {
		segment.onpointerenter = () => light(index + 1)
		segment.onfocus = () => light(index + 1)
	})
	const bar = el('div', { className: 'rating' }, segments)
	bar.onpointerleave = () => light(0)
	bar.addEventListener('focusout', (event) => {
		if (!bar.contains(event.relatedTarget)) light(0)
	})
	return el('div', { className: 'rating-strip' }, [bar, word, anchorLine])
}

// The two-tap version of the rating strip: three buckets, then the scores of the
// chosen bucket, each with one title the profile already gave that score.
function bucketStrip(onRate, card) {
	const strip = el('div', { className: 'rating-strip' })
	const choice = (score, children, onclick) => el('button', { style: `--hue: ${scoreHue(score)}`, onclick }, children)
	const showBuckets = () => strip.replaceChildren(el('div', { className: 'bucket-row' }, RATING_BUCKETS.map((bucket) =>
		choice((bucket.from + bucket.to) / 2, [
			el('strong', { textContent: bucket.label }),
			el('span', { textContent: bucket.hint })
		], () => showScores(bucket)))))
	const showScores = (bucket) => {
		const scores = Array.from({ length: bucket.to - bucket.from + 1 }, (_, offset) => bucket.from + offset)
		strip.replaceChildren(
			el('div', { className: 'bucket-scores' }, scores.map((score) => {
				const anchor = card ? scoreAnchors(card, score)[0] : null
				return choice(score, [
					el('strong', { textContent: `${score} · ${RATING_WORDS[score - 1]}` }),
					...(anchor ? [el('span', { textContent: `like ${anchor.name}` })] : [])
				], () => onRate(score))
			})),
			quietButton('Back', showBuckets))
		// The scores and Back are taller than the buckets, so on a short screen they go below the fold.
		strip.scrollIntoView({ block: 'nearest', behavior: REDUCED_MOTION ? 'auto' : 'smooth' })
	}
	showBuckets()
	return strip
}

// A row of answer buttons; each option is { label, className, onclick }.
function answerRow(options, className = '') {
	return el('div', { className: `answers ${className}` }, options.map((option) =>
		el('button', { textContent: option.label, className: option.className || '', onclick: option.onclick })))
}

function quietButton(label, onclick, title) {
	return el('button', { className: 'btn-ghost btn-sm', textContent: label, onclick, ...(title ? { title } : {}) })
}

// The toast at the bottom says what the last answer did and offers to undo it.
let toastTimer = null
let toastToken = 0
function clearToastTimer() {
	clearTimeout(toastTimer)
	toastTimer = null
	toastToken += 1
}
function actionToast(message, onUndo) {
	const bar = document.getElementById('statusBar')
	const text = document.getElementById('status')
	clearTimeout(toastTimer)
	const token = ++toastToken
	bar.classList.remove('error')
	bar.querySelectorAll('button').forEach((node) => node.remove())
	text.textContent = message
	let button = null
	const arm = () => {
		clearTimeout(toastTimer)
		toastTimer = setTimeout(() => { if (token === toastToken) setStatus('') }, TOAST_MS)
	}
	if (onUndo) {
		button = el('button', {
			className: 'btn-sm',
			textContent: 'Undo',
			onclick: () => {
				setStatus('')
				onUndo()
			}
		})
		button.onfocus = () => clearTimeout(toastTimer)
		button.onblur = arm
		button.onpointerenter = () => clearTimeout(toastTimer)
		button.onpointerleave = () => { if (document.activeElement !== button) arm() }
	}
	if (button) bar.append(button)
	bar.hidden = false
	arm()
}

function stageEmpty(container, message, loading = false) {
	container.replaceChildren(el('div', { className: 'stage stage-empty' }, [
		el('div', { className: 'empty' + (loading ? ' loading' : ''), textContent: message })
	]))
}

function stageError(container, message, onRetry) {
	container.replaceChildren(el('div', { className: 'stage stage-empty' }, [
		el('div', { className: 'empty error-panel' }, [
			el('p', { textContent: message }),
			el('button', { className: 'btn-sm', type: 'button', textContent: 'Retry', onclick: () => onRetry() })
		])
	]))
}

if (typeof module !== 'undefined') module.exports = { RATING_WORDS, RATING_BUCKETS }
