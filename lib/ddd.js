const fs = require('fs')
const path = require('path')
const { execFileGroup } = require('./process')
const cache = require('./cache')
const { isImdbId } = require('./ids')
const { RULES } = require('./contentWarnings')
const { DEFAULT_SETTINGS, dddKey } = require('./warningSettings')
const { FILES, engineArgs, cachePath } = require('./constants')
const { engineJob } = require('./engineJobs')

// Does The Dog Die votes. The engine (engine/src/engine/ddd.py) owns the API
// client and writes one JSON file per IMDb id in .cache/ddd; this module reads
// those files, applies the same vote rule, and asks the engine for lazy fetches
// and the daily backfill.
const DDD = RULES.ddd
const DIR = cachePath(FILES.DDD_DIR)
const PICKS_PATH = cachePath(FILES.PICKS)
const DAY_MS = 24 * 60 * 60 * 1000
// At most 8 titles of 2 requests each, 0.5 s apart, plus retries after a 429.
const FETCH_TIMEOUT_MS = 3 * 60 * 1000
// 70 titles a day at 5 s per request uses about 4,000 of the 5,000 monthly requests.
const BACKFILL_LIMIT = Number(process.env.DDD_BACKFILL_LIMIT) || 70
const BACKFILL_TIMEOUT_MS = 60 * 60 * 1000

// Per-title records are tiny and read for every card on /rate and /live. Keep
// the parsed record until its file's mtime changes.
const records = new Map()

function readRecord(imdbId) {
	if (!isImdbId(imdbId)) return null
	const file = path.join(DIR, `${imdbId}.json`)
	let stat
	try {
		stat = fs.statSync(file)
	} catch {
		records.delete(imdbId)
		return null
	}
	const cached = records.get(imdbId)
	if (cached && cached.mtimeMs === stat.mtimeMs) return cached.record
	const record = JSON.parse(fs.readFileSync(file, 'utf8'))
	records.set(imdbId, { mtimeMs: stat.mtimeMs, record })
	return record
}

function isFresh(record, now = Date.now()) {
	return Boolean(record) && now - Date.parse(record.fetched_at) < DDD.refresh_days * DAY_MS
}

// The most severe severity name with at least `severity_min_votes` votes and
// `severity_share` of the severity votes, or null when none qualifies.
function severityName(severity = {}) {
	const total = Object.values(severity).reduce((sum, count) => sum + count, 0)
	const match = DDD.severity.find(([name]) => (severity[name] || 0) >= DDD.severity_min_votes && severity[name] >= DDD.severity_share * total)
	return match ? match[0] : null
}

// The same rule as ddd.verdict() in the engine, with the levels of the
// settings (warningSettings.js): flagged with at least `min_yes` yes votes and
// no fewer yes than no, at the level of the severity category; clear (level
// null) with at least `min_no` no votes and more no than yes; otherwise null,
// and the TMDB keywords decide. A severity category set to no level does not decide.
function verdict(record, levels = DEFAULT_SETTINGS.levels) {
	const votes = record?.topics?.[String(DDD.topic_id)]
	if (!votes) return null
	const { yes, no, severity = {} } = votes
	const result = { yes, no, severity, dddId: record.ddd_id }
	if (yes >= DDD.min_yes && yes >= no) {
		const level = levels[dddKey(severityName(severity))]
		return level ? { ...result, level } : null
	}
	if (no >= DDD.min_no && no > yes) return { ...result, level: null }
	return null
}

const mediaUrl = (dddId) => `https://www.doesthedogdie.com/media/${dddId}`

// "11 of 12 DDD voters; severity votes: explicit 6"
function evidence({ yes, no, severity }) {
	const counts = Object.entries(severity).filter(([, count]) => count).map(([name, count]) => `${name.toLowerCase()} ${count}`)
	return `${yes} of ${yes + no} DDD voters${counts.length ? `; severity votes: ${counts.join(', ')}` : ''}`
}

// The warning of a flagging verdict. DDD has no topic for rape, so a TMDB
// keyword warning at level `rape` (`keyword`) keeps `rape` when the votes confirm
// an assault at level `sexual_assault` (not only implied).
function toWarning(result, keyword = null) {
	const rape = result.level === 'sexual_assault' && keyword?.level === 'rape'
	const source = rape ? `${keyword.source}; ${evidence(result)}` : evidence(result)
	return { topic: RULES.topic, level: rape ? 'rape' : result.level, source, url: mediaUrl(result.dddId) }
}

// What the /check page says about DDD: null before the first fetch.
function dddStatus(record) {
	if (!record) return null
	if (record.ddd_id === null) return { found: false }
	const votes = record.topics?.[String(DDD.topic_id)]
	return { found: true, url: mediaUrl(record.ddd_id), yes: votes?.yes ?? 0, no: votes?.no ?? 0 }
}

// Fetches the titles without a fresh record, one engine run at a time (shared with backfill and UCM).
// Titles are { id, name, year, kind }; the name, year and kind find a title that DDD does not link to IMDb.
function fetchTitles(titles, exec = execFileGroup) {
	const missing = titles.filter((title) => isImdbId(title.id) && !isFresh(readRecord(title.id)))
	if (!process.env.DDD_API_KEY || !missing.length) return Promise.resolve()
	return engineJob(() => exec(
		'uv',
		engineArgs('ddd-fetch', '--cache-dir', DIR, '--titles', JSON.stringify(missing)),
		{ timeout: FETCH_TIMEOUT_MS }
	))
}

// One backfill run: the titles in the Stremio rows first, then the most-voted pool titles.
async function runBackfill({ exec = execFileGroup, log = console.log } = {}) {
	const { stdout } = await engineJob(() => exec(
		'uv',
		engineArgs('ddd', '--cache-dir', DIR, '--picks', PICKS_PATH, '--limit', String(BACKFILL_LIMIT)),
		{ timeout: BACKFILL_TIMEOUT_MS }
	))
	const summary = stdout.trim().split('\n').filter((line) => /^(ddd|content_warnings|stopped)/.test(line))
	log(`DDD backfill: ${summary.join(' | ') || 'nothing to fetch'}`)
}

module.exports = { readRecord, isFresh, verdict, toWarning, dddStatus, fetchTitles, runBackfill, DIR }
