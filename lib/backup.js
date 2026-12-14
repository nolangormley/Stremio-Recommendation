const crypto = require('crypto')
const fs = require('fs')
const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')
const { FILES } = require('./constants')

const STATE_FILE = FILES.BACKUP_STATE
const KEEP = 60
const SSH_OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
const SSH_TIMEOUT_MS = 10 * 60 * 1000
const BACKUP_NAME = /^ratings-\d{8}-\d{6}\.json$/
let inFlight = null

function stamp(date) {
	const pad = (value) => String(value).padStart(2, '0')
	return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`
}

// Single quotes make the remote shell treat the path as one literal word.
function shellQuote(value) {
	return `'${value.replace(/'/g, `'\\''`)}'`
}

function parseSshTarget(target) {
	const separator = target.indexOf(':')
	if (separator <= 0 || separator === target.length - 1) throw new Error('BACKUP_SSH must be host:dir')
	const host = target.slice(0, separator)
	const dir = target.slice(separator + 1)
	if (!/^[A-Za-z0-9_.@-]+$/.test(host)) throw new Error('BACKUP_SSH host is not valid')
	return { host, dir }
}

function remotePath(host, dir, name) {
	const value = `${dir}/${name}`
	const safe = /^[A-Za-z0-9_./~-]+$/.test(value) ? value : shellQuote(value)
	return `${host}:${safe}`
}

function backupLocal(source, dir, name) {
	fs.mkdirSync(dir, { recursive: true })
	const target = path.join(dir, name)
	const partial = `${target}.tmp`
	try {
		fs.copyFileSync(source, partial)
		fs.renameSync(partial, target)
	} catch (err) {
		fs.rmSync(partial, { force: true })
		throw err
	}
	const old = fs.readdirSync(dir).filter((file) => BACKUP_NAME.test(file)).sort().slice(0, -KEEP)
	for (const file of old) fs.rmSync(path.join(dir, file))
}

function hasLocalBackup(dir) {
	try {
		return fs.readdirSync(dir).some((file) => BACKUP_NAME.test(file))
	} catch {
		return false
	}
}

async function hasSshBackup(target, exec) {
	const { host, dir } = parseSshTarget(target)
	try {
		await exec('ssh', [
			...SSH_OPTIONS,
			host,
			`cd -- ${shellQuote(dir)} && ls -1 | grep -q -E '${BACKUP_NAME.source}'`
		], { timeout: SSH_TIMEOUT_MS })
		return true
	} catch {
		return false
	}
}

async function backupSsh(source, target, name, exec) {
	const { host, dir } = parseSshTarget(target)
	await exec('ssh', [...SSH_OPTIONS, host, `mkdir -p -- ${shellQuote(dir)}`], { timeout: SSH_TIMEOUT_MS })
	await exec('scp', ['-q', ...SSH_OPTIONS, source, remotePath(host, dir, name)], { timeout: SSH_TIMEOUT_MS })
	await exec('ssh', [
		...SSH_OPTIONS,
		host,
		// Newest first, then drop the first KEEP. macOS `head` has no negative counts, so this uses `tail +N`.
		`cd -- ${shellQuote(dir)} && ls -1 | grep -E '${BACKUP_NAME.source}' | sort -r | tail -n +${KEEP + 1} | xargs rm -f --`
	], { timeout: SSH_TIMEOUT_MS })
}

// Copies ratings.json to each destination where it changed since the last
// backup. A destination that fails is tried again on the next run.
function backupRatings(options) {
	if (inFlight) return inFlight
	inFlight = runBackup(options).finally(() => { inFlight = null })
	return inFlight
}

async function runBackup({ localDir, sshTarget, now = new Date(), exec = promisify(execFile), log = console.log }) {
	const source = path.join(cache.CACHE_DIR, FILES.RATINGS)
	if (!fs.existsSync(source)) return {}

	const hash = crypto.createHash('sha256').update(fs.readFileSync(source)).digest('hex')
	const state = cache.read(STATE_FILE) || {}
	const name = `ratings-${stamp(now)}.json`
	const destinations = [
		localDir && {
			key: `local:${localDir}`,
			has: async () => hasLocalBackup(localDir),
			run: async () => backupLocal(source, localDir, name)
		},
		sshTarget && {
			key: `ssh:${sshTarget}`,
			has: () => hasSshBackup(sshTarget, exec),
			run: () => backupSsh(source, sshTarget, name, exec)
		}
	].filter(Boolean)

	const results = {}
	for (const destination of destinations) {
		try {
			if (state[destination.key] === hash && await destination.has()) {
				results[destination.key] = 'unchanged'
				continue
			}
			await destination.run()
			state[destination.key] = hash
			cache.write(STATE_FILE, state)
			results[destination.key] = name
		} catch (err) {
			results[destination.key] = 'failed'
			log(`ratings backup to ${destination.key} failed: ${err.message}`)
		}
	}
	return results
}

module.exports = { backupRatings, KEEP }
