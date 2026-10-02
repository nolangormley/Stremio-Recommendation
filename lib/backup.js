const crypto = require('crypto')
const fs = require('fs')
const path = require('path')
const { execFile } = require('child_process')
const { promisify } = require('util')
const cache = require('./cache')

const STATE_FILE = 'backup-state.json'
const KEEP = 60
const SSH_OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10']
const BACKUP_NAME = /^ratings-\d{8}-\d{6}\.json$/

function stamp(date) {
	const pad = (value) => String(value).padStart(2, '0')
	return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}-${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`
}

// Single quotes make the remote shell treat the path as one literal word.
function shellQuote(value) {
	return `'${value.replace(/'/g, `'\\''`)}'`
}

function backupLocal(source, dir, name) {
	fs.mkdirSync(dir, { recursive: true })
	fs.copyFileSync(source, path.join(dir, name))
	const old = fs.readdirSync(dir).filter((file) => BACKUP_NAME.test(file)).sort().slice(0, -KEEP)
	for (const file of old) fs.rmSync(path.join(dir, file))
}

async function backupSsh(source, target, name, exec) {
	const separator = target.indexOf(':')
	const host = target.slice(0, separator)
	const dir = target.slice(separator + 1)
	await exec('ssh', [...SSH_OPTIONS, host, `mkdir -p -- ${shellQuote(dir)}`])
	await exec('scp', ['-q', ...SSH_OPTIONS, source, `${host}:${dir}/${name}`])
	await exec('ssh', [
		...SSH_OPTIONS,
		host,
		// Newest first, then drop the first KEEP. macOS `head` has no negative counts, so this uses `tail +N`.
		`cd -- ${shellQuote(dir)} && ls -1 | grep -E '${BACKUP_NAME.source}' | sort -r | tail -n +${KEEP + 1} | xargs rm -f --`
	])
}

// Copies ratings.json to each destination where it changed since the last
// backup. A destination that fails is tried again on the next run.
async function backupRatings({ localDir, sshTarget, now = new Date(), exec = promisify(execFile), log = console.log }) {
	const source = path.join(cache.CACHE_DIR, 'ratings.json')
	if (!fs.existsSync(source)) return {}

	const hash = crypto.createHash('sha256').update(fs.readFileSync(source)).digest('hex')
	const state = cache.read(STATE_FILE) || {}
	const name = `ratings-${stamp(now)}.json`
	const destinations = [
		localDir && { key: `local:${localDir}`, run: async () => backupLocal(source, localDir, name) },
		sshTarget && { key: `ssh:${sshTarget}`, run: () => backupSsh(source, sshTarget, name, exec) }
	].filter(Boolean)

	const results = {}
	for (const destination of destinations) {
		if (state[destination.key] === hash) {
			results[destination.key] = 'unchanged'
			continue
		}
		try {
			await destination.run()
			state[destination.key] = hash
			results[destination.key] = name
		} catch (err) {
			results[destination.key] = 'failed'
			log(`ratings backup to ${destination.key} failed: ${err.message}`)
		}
	}
	cache.write(STATE_FILE, state)
	return results
}

module.exports = { backupRatings, KEEP }
