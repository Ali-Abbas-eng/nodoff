// Runs in the download browser's pages: notes where you click and what you search for, so Drowse can learn
// the way to a file. It never records passwords, card numbers, e-mail addresses or any other personal field.
const { ipcRenderer } = require("electron");

const PRIVATE = /pass|pwd|card|cvv|cvc|iban|ssn|email|e-mail|phone|tel|user|login|otp|code|token|secret|captcha/i;
const send = (step) => ipcRenderer.send("fetch-record", step);
const describe = (node) => (node.getAttribute("aria-label") || node.innerText || node.value || node.title || node.alt || "").trim().replace(/\s+/g, " ").slice(0, 120);

addEventListener("click", (event) => {
  const target = event.target instanceof Element ? event.target.closest("a, button, [role=button], input[type=submit], input[type=button], summary, label") : null;
  if (!target) return;
  send({ kind: "click", url: location.href, text: describe(target), href: target.href || null, tag: target.tagName.toLowerCase() });
}, true);

addEventListener("change", (event) => {
  const field = event.target;
  if (!(field instanceof HTMLInputElement) || !["search", "text", ""].includes(field.type)) return;
  const name = `${field.name} ${field.id} ${field.autocomplete} ${field.placeholder} ${field.getAttribute("aria-label") ?? ""}`;
  if (PRIVATE.test(name) || field.value.length > 200) return;
  send({ kind: "typed", url: location.href, typed: field.value, field: field.name || field.id || null });
}, true);
