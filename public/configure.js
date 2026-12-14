// The Stremio settings page (/configure). It builds the selects from the
// manifest's `config` fields and shows the install address with the chosen
// settings. Only changed settings go in the address, so the defaults give the
// plain /manifest.json. The address is http: Stremio opens stremio:// links as
// https, which winnie does not serve, so the user pastes the address instead.

const GROUPS = [
	['use_', 'Sources'],
	['ucm_', 'Unconsenting Media'],
	['ddd_', 'Does The Dog Die votes'],
	['tmdb_', 'TMDB keywords']
]

function el(tag, props = {}, children = []) {
	const node = Object.assign(document.createElement(tag), props)
	for (const child of children) node.append(child)
	return node
}

// "Unconsenting Media: rape on screen" -> "rape on screen" inside its group.
const shortTitle = (title) => title.replace(/^[^:]+: /, '')

function installUrl(fields, form) {
	const changed = Object.fromEntries(fields
		.map((field) => [field.key, form.elements[field.key].value])
		.filter(([key, value]) => value !== fields.find((field) => field.key === key).default))
	const config = Object.keys(changed).length ? `/${encodeURIComponent(JSON.stringify(changed))}` : ''
	return `${location.protocol}//${location.host}${config}/manifest.json`
}

function settingRow(field) {
	const select = el('select', { name: field.key, id: field.key }, field.options.map((option) => el('option', { value: option, textContent: option, selected: option === field.default })))
	select.addEventListener('change', () => select.classList.toggle('changed', select.value !== field.default))
	return el('label', { className: 'setting', htmlFor: field.key }, [el('span', { textContent: shortTitle(field.title) }), select])
}

async function init() {
	const form = document.getElementById('settings')
	const output = document.getElementById('installUrl')
	const status = document.getElementById('status')
	form.replaceChildren()
	status.classList.remove('error')
	status.replaceChildren()
	try {
		const res = await fetch('/manifest.json')
		const text = await res.text()
		let manifest = {}
		try { manifest = text ? JSON.parse(text) : {} } catch { manifest = {} }
		if (!res.ok) throw new Error(manifest.error || res.statusText)
		const { config: fields = [] } = manifest
		for (const [prefix, legend] of GROUPS) {
			const group = fields.filter((field) => field.key.startsWith(prefix))
			if (group.length) form.append(el('fieldset', {}, [el('legend', { textContent: legend }), ...group.map(settingRow)]))
		}
		const update = () => {
			output.value = installUrl(fields, form)
			status.textContent = ''
		}
		form.onchange = update
		update()
		document.getElementById('copy').onclick = async () => {
			try {
				await navigator.clipboard.writeText(output.value)
				status.textContent = 'Copied. In Stremio, open Add-ons and paste it into the search box.'
			} catch {
				output.select()
				status.textContent = 'Select the address and copy it.'
			}
		}
	} catch (err) {
		status.classList.add('error')
		status.replaceChildren(
			el('span', { textContent: `Could not load settings: ${err.message}` }),
			el('button', { className: 'btn-sm', type: 'button', textContent: 'Retry', onclick: () => init() })
		)
	}
}

init()
