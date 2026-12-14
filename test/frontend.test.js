const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')

const publicDir = path.join(__dirname, '..', 'public')
const read = (name) => fs.readFileSync(path.join(publicDir, name), 'utf8')

function luminance(hex) {
	const [r, g, b] = hex.match(/[0-9a-f]{2}/gi).map((part) => {
		const value = parseInt(part, 16) / 255
		return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
	})
	return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(first, second) {
	const a = luminance(first)
	const b = luminance(second)
	return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

test('filled accent controls and links pass WCAG AA contrast', () => {
	const css = read('app.css')
	const token = (name) => css.match(new RegExp(`--${name}: (#[0-9a-f]{6})`))[1]
	assert.ok(contrast('#ffffff', token('accent')) >= 4.5)
	assert.ok(contrast('#ffffff', token('accent-hover')) >= 4.5)
	assert.ok(contrast(token('link'), token('bg')) >= 4.5)
	assert.ok(contrast(token('link'), token('surface')) >= 4.5)
})

test('reduced motion disables animation and transition instead of stretching them', () => {
	const css = read('app.css')
	const block = css.match(/@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}/)[1]
	assert.match(block, /animation:\s*none !important/)
	assert.match(block, /transition:\s*none !important/)
	assert.doesNotMatch(block, /animation-duration/)
	assert.match(read('stage.js'), /REDUCED_MOTION \? 'auto' : 'smooth'/)
	assert.match(read('live.js'), /REDUCED_MOTION \? 'auto' : 'smooth'/)
})

test('every page has landmarks, labelled controls and polite status regions', () => {
	for (const file of ['live.html', 'rate.html', 'check.html', 'configure.html']) {
		const html = read(file)
		assert.match(html, /<main\b/, file)
		assert.match(html, /<h1\b/, file)
		if (file !== 'configure.html') assert.match(html, /aria-current="page"/, file)
	}
	for (const file of ['live.html', 'rate.html', 'check.html', 'configure.html']) {
		assert.match(read(file), /id="status"[^>]*role="status"/, file)
	}
	assert.match(read('check.html'), /<label for="q"/)
	assert.match(read('check.html'), /id="resultCount"[^>]*role="status"/)
	assert.match(read('check.html'), /Unconsenting Media/)
	assert.match(read('check.html'), /Does The Dog Die/)
	assert.match(read('check.html'), /household warning label/i)
	assert.match(read('live.html'), /role="group" aria-labelledby="membersHeading"/)
	assert.match(read('live.html'), /aria-labelledby="inboxTitle"/)
	assert.match(read('rate.html'), /aria-labelledby="inboxTitle"/)
	assert.match(read('rate.html'), /role="tablist"/)
	assert.match(read('rate.html'), /role="tabpanel"/)
	assert.match(read('live.html'), /id="go"[^>]*disabled/)
})

test('toggles expose pressed and expanded state without ARIA IDL assignments', () => {
	const live = read('live.js')
	assert.match(live, /setAttribute\('aria-pressed'/)
	assert.match(live, /setAttribute\('aria-expanded'/)
	assert.match(read('rate.js'), /setAttribute\('aria-pressed'/)
	assert.match(read('rate.js'), /setAttribute\('aria-selected'/)
	assert.match(read('feedback.js'), /setAttribute\('aria-pressed'/)
	for (const file of ['rate.js', 'stage.js', 'detail.js', 'emblems.js']) {
		const source = read(file)
		assert.doesNotMatch(source, /ariaPressed\b/, file)
		assert.doesNotMatch(source, /ariaLabel\b/, file)
		assert.doesNotMatch(source, /ariaHidden\b/, file)
	}
})

test('dialogs, detail triggers and external links have accessible names', () => {
	const detail = read('detail.js')
	assert.match(detail, /aria-labelledby', 'detailTitle'/)
	assert.match(detail, /id: 'detailTitle'/)
	assert.match(detail, /aria-label', `Details for \$\{card\.name\}`/)
	assert.match(detail, /event\.key === 'Enter' \|\| event\.key === ' '/)
	const media = read('media.js')
	assert.match(media, /opens in a new tab/)
	const check = read('check.js')
	assert.match(check, /opens in a new tab/)
	assert.match(read('questions.js'), /question-error'[\s\S]*role', 'alert'|role', 'alert'/)
	assert.match(read('questions.js'), /aria-labelledby', textId/)
	assert.match(read('questions.js'), /htmlFor: inputId/)
})

test('the toast keeps live text separate from Undo and pauses while hovered or focused', () => {
	const stage = read('stage.js')
	assert.match(read('dom.js'), /text\.textContent = message/)
	assert.match(stage, /setStatusContent\(bar, text, message, \{ button \}\)/)
	assert.match(stage, /button\.onfocus = \(\) => clearTimeout\(toastTimer\)/)
	assert.match(stage, /button\.onpointerenter = \(\) => clearTimeout\(toastTimer\)/)
	assert.match(read('rate.html'), /<div id="statusBar"[^>]*>\s*<span id="status" role="status"/)
})

test('pair key hints sit inside the pair stage and skip/undo is consistent', () => {
	const pairs = read('pairs.js')
	assert.match(pairs, /pairKeys\(\)\s*\]\)\s*\]\)\)/)
	assert.doesNotMatch(pairs, /\]\), pairKeys\(\)\)/)
	const history = read('history.js')
	assert.match(history, /watchHistory\.undoStack\.push\(\{ item, saved: false \}\)/)
	assert.match(history, /actionToast\(only \?/)
	const feedback = read('feedback.js')
	assert.match(feedback, /feedback\.undoStack\.push\(\{ card, saved: false \}\)/)
	const formats = read('formats.js')
	assert.match(formats, /formatDeck\.undoStack\.push\(\{ card, saved: false \}\)/)
	assert.match(formats, /decided/)
	assert.doesNotMatch(formats, /labelled/)
})

test('remote Back undoes when no dialog is open', () => {
	for (const file of ['rate.js', 'history.js', 'feedback.js', 'formats.js', 'live.js']) {
		assert.match(read(file), /GoBack/, file)
	}
	assert.match(read('live.js'), /event\.defaultPrevented \|\| document\.querySelector\('dialog\[open\]'\)/)
})

test('failed loads have error panels and retries instead of empty states', () => {
	const stage = read('stage.js')
	assert.match(stage, /function stageError/)
	for (const file of ['rate.js', 'history.js', 'feedback.js', 'formats.js']) {
		assert.match(read(file), /stageError\(/, file)
	}
	assert.match(stage, /'Retry'/)
	assert.match(read('rate.js'), /function showProfileError/)
	assert.match(read('configure.js'), /Could not load settings/)
	assert.match(read('live.js'), /state\.optionsLoaded && !state\.optionsError/)
	assert.match(read('live.js'), /Pick at least one person\./)
})

test('warning labels report errors inline and use the active profile', () => {
	const emblems = read('emblems.js')
	assert.doesNotMatch(emblems, /alert\(/)
	assert.doesNotMatch(emblems, /localStorage\.getItem\('profile'\)/)
	assert.match(emblems, /function labelProfile/)
	assert.match(emblems, /profile: labelProfile\(profile\)/)
	assert.match(read('check.js'), /labelPicker\(result, refreshResults, 'household'\)/)
	assert.match(read('detail.js'), /detail\.members\)/)
})

test('mobile and TV layout keeps safe areas, touch targets and modal scrolling', () => {
	const css = read('app.css')
	assert.match(css, /--gutter-start: max\(var\(--space-4\), env\(safe-area-inset-left\)\)/)
	assert.match(css, /--gutter-end: max\(var\(--space-4\), env\(safe-area-inset-right\)\)/)
	assert.match(css, /100dvh/)
	assert.match(css, /overflow: auto/)
	assert.match(css, /\(pointer: coarse\)/)
	assert.match(css, /min-height: 2\.75rem/)
	assert.match(read('rate.js'), /scrollIntoView/)
	assert.match(read('rate.css'), /person-name \{ max-width:/)
})

test('pages load shared dom helpers and do not block first paint on Google Fonts', () => {
	for (const file of ['live.html', 'rate.html', 'check.html', 'configure.html']) {
		const html = read(file)
		assert.match(html, /<script src="dom\.js"><\/script>/, file)
		assert.doesNotMatch(html, /fonts\.googleapis\.com/, file)
	}
	const css = read('app.css')
	assert.doesNotMatch(css, /\.segmented/)
	assert.match(css, /--font: system-ui/)
	assert.match(css, /^\.page-narrow \{ --page-width: 56rem; \}$/m)
	assert.doesNotMatch(css, /body:has\(\.page-narrow\)/, 'the header keeps the same width on every page')
	assert.doesNotMatch(read('live.css'), /\.question\b/)
})

test('live reactions replace all three picks, tag saves, and undo the whole screen', () => {
	const live = read('live.js')
	assert.match(live, /source: 'live'/)
	assert.match(live, /found = await fetchPicks\(PICKS_SHOWN, \[\]\)/)
	assert.match(live, /state\.slots = .*found\.slice\(0, PICKS_SHOWN\)/)
	assert.match(live, /function uniquePicks/)
	assert.match(live, /slots: before\.slots/)
	assert.match(live, /session: before\.session/)
	assert.match(live, /state\.slots = last\.slots\.slice\(\)/)
	assert.match(live, /state\.session = \{ \.\.\.last\.session \}/)
	assert.match(live, /'Not tonight'/)
	assert.match(live, /VERDICT_FOR = \{ up: 'want', down: 'pass' \}/)
	assert.match(read('feedback.js'), /holdout: true, testSet: true/)
})

test('minor lows: profile form replaces prompt, check retry, profile error handling', () => {
	assert.doesNotMatch(read('rate.js'), /window\.prompt\(|\bprompt\(/)
	assert.match(read('rate.html'), /id="addProfileDialog"/)
	assert.match(read('rate.html'), /Stremio addon reinstall/)
	assert.match(read('check.js'), /retryDdd/)
	assert.match(read('check.js'), /refreshResults/)
	assert.match(read('check.js'), /article\.dataset\.tmdbId/)
	assert.match(read('live.js'), /if \(!state\.optionsLoaded \|\| state\.optionsError\)/)
	assert.match(read('stage.js'), /Number\.isFinite\(progress\)/)
})
