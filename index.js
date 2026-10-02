require('dotenv').config()
const addonInterface = require('./addon')
const { createServer } = require('./lib/server')
const { refresh } = require('./lib/refresh')
const { backupRatings } = require('./lib/backup')

const PORT = process.env.PORT || 7000
const REFRESH_INTERVAL_HOURS = Number(process.env.REFRESH_INTERVAL_HOURS) || 12
const BACKUP_INTERVAL_HOURS = Number(process.env.BACKUP_INTERVAL_HOURS) || 12

createServer(addonInterface).listen(PORT, () => {
	console.log(`Addon: http://localhost:${PORT}/manifest.json`)
	console.log(`Rate your watch history: http://localhost:${PORT}/rate`)
})

refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
setInterval(() => {
	refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
}, REFRESH_INTERVAL_HOURS * 60 * 60 * 1000)

function backup() {
	backupRatings({ localDir: process.env.BACKUP_DIR, sshTarget: process.env.BACKUP_SSH })
		.then((results) => {
			for (const [destination, result] of Object.entries(results)) console.log(`ratings backup ${destination}: ${result}`)
		})
		.catch((err) => console.error('ratings backup failed:', err.message))
}
backup()
setInterval(backup, BACKUP_INTERVAL_HOURS * 60 * 60 * 1000)
