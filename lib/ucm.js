const fs = require('fs')
const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')
const { RULES } = require('./contentWarnings')

// Unconsenting Media entries. The engine (engine/src/engine/ucm.py) owns the
// API client and writes all entries to .cache/ucm.json, keyed by IMDb id; this
// module reads that file and applies the same flag rule.
const UCM = RULES.ucm
const SEVERITY = Object.keys(RULES.levels)
const FILE = path.join(cache.CACHE_DIR, 'ucm.json')
const ENGINE_DIR = path.join(__dirname, '..', 'engine')
const DDD_DIR = path.join(cache.CACHE_DIR, 'ddd')
// About 270 requests at 3.5 s each, plus retries.
const SYNC_TIMEOUT_MS = 60 * 60 * 1000

// The file is a few MB, so it is parsed again only when it changes.
let loaded = { mtimeMs: null, items: {} }

function readItems() {
	if (!fs.existsSync(FILE)) return {}
	const { mtimeMs } = fs.statSync(FILE)
	if (mtimeMs !== loaded.mtimeMs) loaded = { mtimeMs, items: JSON.parse(fs.readFileSync(FILE, 'utf8')).items }
	return loaded.items
}

function readRecord(imdbId) {
	return readItems()[imdbId] || null
}

// The flag order that decides the level. With a `harassment` level (a Stremio
// setting, see addonConfig.js), sexual harassment also decides, after the more
// severe levels.
function levelsFor(harassment) {
	if (!harassment) return UCM.levels
	return [...UCM.levels, ['sexual_harassment', harassment]].sort(([, first], [, second]) => SEVERITY.indexOf(first) - SEVERITY.indexOf(second))
}

// The same rule as ucm.verdict() in the engine: the first flag in the `levels`
// order gives the level; `no_rape` without such a flag clears (level null);
// otherwise null, and DDD or the TMDB keywords decide.
function verdict(record, { harassment = null } = {}) {
	if (!record) return null
	const flags = new Set(record.flags)
	const match = levelsFor(harassment).find(([flag]) => flags.has(flag))
	if (!match && !flags.has('no_rape')) return null
	return { level: match ? match[1] : null, flags: record.flags, url: record.url }
}

// "Unconsenting Media: rape on screen, attempted rape", in the `flag_names` order.
function evidence({ level, flags }) {
	const shown = new Set(level ? flags.filter((flag) => flag !== 'no_rape') : flags)
	const names = Object.entries(UCM.flag_names).filter(([flag]) => shown.has(flag)).map(([, name]) => name)
	return `Unconsenting Media: ${names.join(', ')}`
}

// An entry that decides replaces the DDD and TMDB warnings, also when it says there is no rape.
function applyUcm(warnings, record, options) {
	const result = verdict(record, options)
	if (!result) return warnings
	if (!result.level) return []
	return [{ topic: RULES.topic, level: result.level, source: evidence(result), url: result.url }]
}

// What the /check page says about Unconsenting Media: null before the first sync.
function ucmStatus(record, synced = fs.existsSync(FILE)) {
	if (!synced) return null
	return record ? { found: true, url: record.url, flags: evidence({ level: null, flags: record.flags }) } : { found: false }
}

// Downloads all entries when the cache is older than `refresh_days`, then rebuilds the engine's warnings.
async function runSync({ exec = promisify(execFile), log = console.log } = {}) {
	const { stdout } = await exec(
		'uv',
		['--directory', ENGINE_DIR, 'run', 'engine', 'ucm', '--cache', FILE, '--ddd-cache', DDD_DIR],
		{ timeout: SYNC_TIMEOUT_MS }
	)
	const summary = stdout.trim().split('\n').filter((line) => /^(ucm|content_warnings)/.test(line))
	log(`Unconsenting Media sync: ${summary.join(' | ')}`)
}

module.exports = { readRecord, verdict, applyUcm, ucmStatus, runSync, FILE }
