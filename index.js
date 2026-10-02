require('dotenv').config()
const addonInterface = require('./addon')
const { createServer } = require('./lib/server')
const { refresh } = require('./lib/refresh')

const PORT = process.env.PORT || 7000
const REFRESH_INTERVAL_HOURS = Number(process.env.REFRESH_INTERVAL_HOURS) || 12

createServer(addonInterface).listen(PORT, () => {
	console.log(`Addon: http://localhost:${PORT}/manifest.json`)
	console.log(`Rate your watch history: http://localhost:${PORT}/rate`)
})

refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
setInterval(() => {
	refresh().catch((err) => console.error('recommendation refresh failed:', err.message))
}, REFRESH_INTERVAL_HOURS * 60 * 60 * 1000)
