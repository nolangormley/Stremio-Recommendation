// Runs engine maintenance commands (DDD lazy fetch/backfill, UCM sync) one at
// a time, so they do not compete for the database lock or the DDD quota.
let tail = Promise.resolve()

function engineJob(run) {
	const next = tail.then(run)
	tail = next.catch(() => {})
	return next
}

module.exports = { engineJob }
