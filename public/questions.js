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
		await api(`/api/questions/${encodeURIComponent(question.id)}/answer`, { ...answer, profile: answeringProfile() })
		card.classList.add('answered')
		card.replaceChildren(el('div', { className: 'question-done', textContent: 'Thanks. The worker reads this on its next run.' }))
		setTimeout(() => {
			card.remove()
			updateInbox()
		}, 2000)
	} catch (err) {
		card.querySelectorAll('button, input').forEach((control) => { control.disabled = false })
		card.querySelector('.question-error')?.remove()
		card.append(el('div', { className: 'question-error', textContent: `Could not send the answer: ${err.message}` }))
	}
}
