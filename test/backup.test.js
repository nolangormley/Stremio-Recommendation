const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { execFileSync } = require('child_process')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const { backupRatings, KEEP } = require('../lib/backup')

const localDir = path.join(cacheDir, 'backups')
const now = new Date(2026, 9, 2, 14, 31, 55)
const quiet = () => {}

function writeRatings(contents) {
	fs.writeFileSync(path.join(cacheDir, 'ratings.json'), JSON.stringify(contents))
}

function fakeExec({ fail = false } = {}) {
	const calls = []
	const exec = async (command, args) => {
		calls.push([command, args])
		if (fail) throw new Error('host down')
	}
	exec.calls = calls
	return exec
}

beforeEach(() => {
	for (const name of ['ratings.json', 'backup-state.json']) fs.rmSync(path.join(cacheDir, name), { force: true })
	fs.rmSync(localDir, { recursive: true, force: true })
})

test('copies ratings to the local folder with a dated name', async () => {
	writeRatings({ profiles: { alex: {} } })
	const results = await backupRatings({ localDir, now, log: quiet })

	assert.deepEqual(results, { [`local:${localDir}`]: 'ratings-20261002-143155.json' })
	assert.equal(
		fs.readFileSync(path.join(localDir, 'ratings-20261002-143155.json'), 'utf8'),
		fs.readFileSync(path.join(cacheDir, 'ratings.json'), 'utf8')
	)
})

test('skips destinations whose copy is already current', async () => {
	writeRatings({ profiles: {} })
	await backupRatings({ localDir, now, log: quiet })
	const again = await backupRatings({ localDir, now: new Date(2026, 9, 3), log: quiet })

	assert.deepEqual(again, { [`local:${localDir}`]: 'unchanged' })
	assert.equal(fs.readdirSync(localDir).length, 1)
})

test('keeps only the newest backups in the local folder', async () => {
	fs.mkdirSync(localDir, { recursive: true })
	for (let ii = 0; ii < KEEP + 5; ii++) {
		fs.writeFileSync(path.join(localDir, `ratings-20250101-${String(ii).padStart(6, '0')}.json`), '{}')
	}
	fs.writeFileSync(path.join(localDir, 'notes.txt'), 'not a backup')
	writeRatings({ profiles: {} })
	await backupRatings({ localDir, now, log: quiet })

	const files = fs.readdirSync(localDir)
	assert.equal(files.filter((file) => file.startsWith('ratings-')).length, KEEP)
	assert.ok(files.includes('ratings-20261002-143155.json'))
	assert.ok(files.includes('notes.txt'))
	assert.ok(!files.includes('ratings-20250101-000000.json'))
})

test('sends the backup over ssh and scp', async () => {
	writeRatings({ profiles: {} })
	const exec = fakeExec()
	await backupRatings({ sshTarget: 'winnie:backups/stremio', now, exec, log: quiet })

	const [mkdir, copy, prune] = exec.calls
	assert.equal(mkdir[0], 'ssh')
	assert.equal(mkdir[1].at(-1), "mkdir -p -- 'backups/stremio'")
	assert.equal(copy[0], 'scp')
	assert.equal(copy[1].at(-1), 'winnie:backups/stremio/ratings-20261002-143155.json')
	assert.match(prune[1].at(-1), /^cd -- 'backups\/stremio' && /)
})

test('a failed remote backup does not block the local one and is retried next run', async () => {
	writeRatings({ profiles: {} })
	const options = { localDir, sshTarget: 'winnie:backups/stremio', now, log: quiet }
	const first = await backupRatings({ ...options, exec: fakeExec({ fail: true }) })

	assert.equal(first[`local:${localDir}`], 'ratings-20261002-143155.json')
	assert.equal(first['ssh:winnie:backups/stremio'], 'failed')

	const second = await backupRatings({ ...options, exec: fakeExec() })
	assert.equal(second[`local:${localDir}`], 'unchanged')
	assert.equal(second['ssh:winnie:backups/stremio'], 'ratings-20261002-143155.json')
})

test('the remote prune command keeps the newest backups with macOS tools', async () => {
	writeRatings({ profiles: {} })
	const exec = fakeExec()
	await backupRatings({ sshTarget: 'host:prune test', now, exec, log: quiet })
	const pruneCommand = exec.calls[2][1].at(-1)

	const remoteHome = path.join(cacheDir, 'remote-home')
	const dir = path.join(remoteHome, 'prune test')
	fs.mkdirSync(dir, { recursive: true })
	for (let ii = 0; ii < KEEP + 3; ii++) {
		fs.writeFileSync(path.join(dir, `ratings-20250101-${String(ii).padStart(6, '0')}.json`), '{}')
	}
	fs.writeFileSync(path.join(dir, 'keep-me.txt'), '')
	execFileSync('sh', ['-c', pruneCommand], { cwd: remoteHome })

	const files = fs.readdirSync(dir)
	assert.equal(files.filter((file) => file.startsWith('ratings-')).length, KEEP)
	assert.ok(!files.includes('ratings-20250101-000000.json'))
	assert.ok(files.includes(`ratings-20250101-${String(KEEP + 2).padStart(6, '0')}.json`))
	assert.ok(files.includes('keep-me.txt'))
})

test('does nothing before any ratings exist', async () => {
	assert.deepEqual(await backupRatings({ localDir, now, log: quiet }), {})
})
