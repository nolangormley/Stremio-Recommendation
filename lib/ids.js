const IMDB_ID = /^tt\d+$/

function isImdbId(id) {
	return typeof id === 'string' && IMDB_ID.test(id)
}

module.exports = { isImdbId }
