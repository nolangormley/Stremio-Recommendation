const fs = require('fs')
const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')
const { RULES } = require('./contentWarnings')
const { applyOverride, overrideLevel } = require('./warningOverrides')

// Does The Dog Die votes. The engine (engine/src/engine/ddd.py) owns the API
// client and writes one JSON file per IMDb id in .cache/ddd; this module reads
// those files, applies the same vote rule, and asks the engine for lazy fetches
// and the daily backfill.
const DDD = RULES.ddd
const DIR = path.join(cache.CACHE_DIR, 'ddd')
const ENGINE_DIR = path.join(__dirname, '..', 'engine')
const PICKS_PATH = path.join(cache.CACHE_DIR, 'engine-picks.json')
const IMDB_ID = /^tt\d+$/
const DAY_MS = 24 * 60 * 60 * 1000
// At most 8 titles of 2 requests each, 0.5 s apart, plus retries after a 429.
const FETCH_TIMEOUT_MS = 3 * 60 * 1000
// 70 titles a day at 5 s per request uses about 4,000 of the 5,000 monthly requests.
const BACKFILL_LIMIT = Number(process.env.DDD_BACKFILL_LIMIT) || 70
const BACKFILL_TIMEOUT_MS = 60 * 60 * 1000

function readRecord(imdbId) {
	if (!IMDB_ID.test(imdbId || '')) return null
	const file = path.join(DIR, `${imdbId}.json`)
	return fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : null
}

function isFresh(record, now = Date.now()) {
	return Boolean(record) && now - Date.parse(record.fetched_at) < DDD.refresh_days * DAY_MS
}

// The most severe level with at least `severity_min_votes` votes and `severity_share` of the severity votes.
function severityLevel(severity = {}) {
	const total = Object.values(severity).reduce((sum, count) => sum + count, 0)
	const match = DDD.severity.find(([name]) => (severity[name] || 0) >= DDD.severity_min_votes && severity[name] >= DDD.severity_share * total)
	return match ? match[1] : 'sexual_assault'
}

// The same rule as ddd.verdict() in the engine: flagged with at least `min_yes`
// yes votes and no fewer yes than no; clear (level null) with at least `min_no`
// no votes and more no than yes; otherwise null, and the TMDB keywords decide.
function verdict(record) {
	const votes = record?.topics?.[String(DDD.topic_id)]
	if (!votes) return null
	const { yes, no, severity = {} } = votes
	const result = { yes, no, severity, dddId: record.ddd_id }
	if (yes >= DDD.min_yes && yes >= no) return { ...result, level: severityLevel(severity) }
	if (no >= DDD.min_no && no > yes) return { ...result, level: null }
	return null
}

const mediaUrl = (dddId) => `https://www.doesthedogdie.com/media/${dddId}`

// "11 of 12 DDD voters; severity votes: explicit 6"
function evidence({ yes, no, severity }) {
	const counts = Object.entries(severity).filter(([, count]) => count).map(([name, count]) => `${name.toLowerCase()} ${count}`)
	return `${yes} of ${yes + no} DDD voters${counts.length ? `; severity votes: ${counts.join(', ')}` : ''}`
}

// DDD votes replace the other warnings where they decide, also when the voters say no.
// DDD has no topic for rape, so a `rape` warning from a TMDB keyword stays `rape` when the votes confirm an assault on screen (not only implied).
function applyDdd(warnings, record) {
	const result = verdict(record)
	if (!result) return warnings
	if (!result.level) return []
	const rape = result.level === 'sexual_assault' && warnings.find((warning) => warning.level === 'rape' && warning.source.startsWith('TMDB keyword:'))
	const source = rape ? `${rape.source.split('; ')[0]}; ${evidence(result)}` : evidence(result)
	return [{ topic: RULES.topic, level: rape ? 'rape' : result.level, source, url: mediaUrl(result.dddId) }]
}

// The warnings a title shows: the household label if there is one, else the newest cached DDD votes over the TMDB keywords.
function resolveWarnings(imdbId, warnings = []) {
	return applyOverride(imdbId, applyDdd(warnings, readRecord(imdbId)))
}

// Applies the household labels and the newest cached votes to cards that carry
// engine warnings, so a label, a lazy fetch or a backfill shows at once, without
// an engine rebuild. `label` is the household label, or null.
function withDdd(cards) {
	return cards.map((card) => ({ ...card, warnings: resolveWarnings(card.id, card.warnings), label: overrideLevel(card.id) }))
}

// What the /check page says about DDD: null before the first fetch.
function dddStatus(record) {
	if (!record) return null
	if (record.ddd_id === null) return { found: false }
	const votes = record.topics?.[String(DDD.topic_id)]
	return { found: true, url: mediaUrl(record.ddd_id), yes: votes?.yes ?? 0, no: votes?.no ?? 0 }
}

let queue = Promise.resolve()

// Fetches the titles without a fresh record, one engine run at a time.
// Titles are { id, name, year, kind }; the name, year and kind find a title that DDD does not link to IMDb.
function fetchTitles(titles, exec = promisify(execFile)) {
	const missing = titles.filter((title) => IMDB_ID.test(title.id || '') && !isFresh(readRecord(title.id)))
	if (!process.env.DDD_API_KEY || !missing.length) return Promise.resolve()
	const run = queue.then(() => exec(
		'uv',
		['--directory', ENGINE_DIR, 'run', 'engine', 'ddd-fetch', '--cache-dir', DIR, '--titles', JSON.stringify(missing)],
		{ timeout: FETCH_TIMEOUT_MS }
	))
	queue = run.catch(() => {})
	return run
}

// One backfill run: the titles in the Stremio rows first, then the most-voted pool titles.
async function runBackfill({ exec = promisify(execFile), log = console.log } = {}) {
	const { stdout } = await exec(
		'uv',
		['--directory', ENGINE_DIR, 'run', 'engine', 'ddd', '--cache-dir', DIR, '--picks', PICKS_PATH, '--limit', String(BACKFILL_LIMIT)],
		{ timeout: BACKFILL_TIMEOUT_MS }
	)
	const summary = stdout.trim().split('\n').filter((line) => /^(ddd|content_warnings|stopped)/.test(line))
	log(`DDD backfill: ${summary.join(' | ') || 'nothing to fetch'}`)
}

module.exports = { readRecord, isFresh, verdict, applyDdd, resolveWarnings, withDdd, dddStatus, fetchTitles, runBackfill, DIR }
