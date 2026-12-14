// Reads a fetch Response as JSON with an error message that survives non-JSON
// proxies and server errors.
async function readJson(res, label = 'Request') {
	if (res.ok === false) {
		let detail = ''
		if (typeof res.text === 'function') {
			try {
				const text = await res.text()
				if (text) {
					const data = JSON.parse(text)
					detail = data?.error?.message || (typeof data?.error === 'string' ? data.error : '') || data?.status_message || ''
				}
			} catch {}
		}
		const status = res.status ? ` ${res.status}` : ''
		throw Object.assign(new Error(detail || `${label} failed:${status}`), { status: res.status })
	}
	if (typeof res.text === 'function') {
		const text = await res.text()
		if (!text) return {}
		try {
			return JSON.parse(text)
		} catch {
			throw new Error(`${label} returned invalid JSON`)
		}
	}
	return res.json()
}

module.exports = { readJson }
