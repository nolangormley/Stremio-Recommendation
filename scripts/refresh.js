require('dotenv').config()
const { refresh } = require('../lib/refresh')

refresh(console.log).catch((err) => {
	console.error(err)
	process.exit(1)
})
