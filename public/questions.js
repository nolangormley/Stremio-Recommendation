// The questions card: open questions from the Picks Lab worker, shown above
// the tabs. It uses state, api(), el() and setStatus() from rate.html.

async function loadQuestions() {
	const container = document.getElementById('questions')
	let open
	try {
		open = await api('/api/questions')
	} catch {
		container.replaceChildren()
		return
	}
	container.replaceChildren(...open.map(questionCard))
}

function questionCard(question) {
	const textInput = el('input', { type: 'text', placeholder: 'Or say it in your own words', maxLength: 500 })
	const card = el('div', { className: 'question' }, [
		el('div', { className: 'question-label', textContent: 'Question from the picks worker' }),
		el('div', { className: 'question-text', textContent: question.question }),
		question.context ? el('p', { className: 'question-context', textContent: question.context }) : '',
		el('div', { className: 'question-options' }, question.options.map((option) => el('button', {
			textContent: option,
			onclick: () => sendAnswer(question, card, { option, text: textInput.value })
		}))),
		el('form', {
			className: 'question-free',
			onsubmit: (event) => {
				event.preventDefault()
				if (textInput.value.trim()) sendAnswer(question, card, { text: textInput.value })
			}
		}, [textInput, el('button', { type: 'submit', textContent: 'Send' })])
	])
	return card
}

async function sendAnswer(question, card, answer) {
	card.querySelectorAll('button, input').forEach((control) => { control.disabled = true })
	try {
		await api(`/api/questions/${encodeURIComponent(question.id)}/answer`, { ...answer, profile: state.profile })
		card.replaceChildren(el('div', { className: 'question-done', textContent: 'Thanks. The worker reads this on its next run.' }))
		setTimeout(() => card.remove(), 3000)
	} catch (err) {
		card.querySelectorAll('button, input').forEach((control) => { control.disabled = false })
		setStatus(`Could not send the answer: ${err.message}`, true)
	}
}
