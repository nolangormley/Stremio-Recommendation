// Open questions from the Picks Lab worker, in the #inbox dialog. The inbox
// button shows how many are open. /rate and /live load it; it uses api() and el() of the page script.

// Gives the profile that answers, or null. Each page sets it with loadQuestions().
let answeringProfile = () => null

async function loadQuestions(profileOf) {
	answeringProfile = profileOf
	const container = document.getElementById('questions')
	let open
	try {
		open = await api('/api/questions')
	} catch {
		container.replaceChildren()
		updateInbox()
		return
	}
	container.replaceChildren(...open.map(questionCard))
	updateInbox()
}

function updateInbox() {
	const count = document.querySelectorAll('#questions .question:not(.answered)').length
	const button = document.getElementById('inboxBtn')
	button.hidden = !count
	button.textContent = count === 1 ? '1 question for you' : `${count} questions for you`
	if (!count && document.getElementById('inbox').open) document.getElementById('inbox').close()
}

document.getElementById('inboxBtn').onclick = () => document.getElementById('inbox').showModal()

function questionCard(question) {
	const textId = `question-text-${encodeURIComponent(question.id)}`
	const inputId = `question-input-${encodeURIComponent(question.id)}`
	const textInput = el('input', { type: 'text', id: inputId, placeholder: 'Or say it in your own words', maxLength: 500 })
	const questionText = el('div', { className: 'question-text', id: textId, textContent: question.question })
	const options = el('div', { className: 'question-options' }, question.options.map((option) => el('button', {
		type: 'button',
		textContent: option,
		onclick: () => sendAnswer(question, card, { option, text: textInput.value })
	})))
	options.setAttribute('role', 'group')
	options.setAttribute('aria-labelledby', textId)
	const card = el('div', { className: 'question' }, [
		el('div', { className: 'question-label', textContent: 'Question from the picks worker' }),
		questionText,
		question.context ? el('p', { className: 'question-context', textContent: question.context }) : '',
		options,
		el('form', {
			className: 'question-free',
			onsubmit: (event) => {
				event.preventDefault()
				if (textInput.value.trim()) sendAnswer(question, card, { text: textInput.value })
			}
		}, [
			el('label', { className: 'sr-only', htmlFor: inputId, textContent: 'Or say it in your own words' }),
			textInput,
			el('button', { type: 'submit', textContent: 'Send' })
		])
	])
	card.setAttribute('role', 'group')
	card.setAttribute('aria-labelledby', textId)
	return card
}

async function sendAnswer(question, card, answer) {
	card.querySelectorAll('button, input').forEach((control) => { control.disabled = true })
	try {
		await api(`/api/questions/${encodeURIComponent(question.id)}/answer`, { ...answer, profile: answeringProfile() })
		card.classList.add('answered')
		const done = el('div', { className: 'question-done', textContent: 'Thanks. The worker reads this on its next run.' })
		done.setAttribute('role', 'status')
		card.replaceChildren(done)
		updateInbox()
		setTimeout(() => {
			card.remove()
			updateInbox()
		}, 2000)
	} catch (err) {
		card.querySelectorAll('button, input').forEach((control) => { control.disabled = false })
		card.querySelector('.question-error')?.remove()
		const error = el('div', { className: 'question-error', textContent: `Could not send the answer: ${err.message}` })
		error.setAttribute('role', 'alert')
		card.append(error)
	}
}
