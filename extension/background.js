// Passes messages between the Netflix tab and the Nodoff app on this computer.
const APP = "http://127.0.0.1:47615";

chrome.runtime.onMessage.addListener((message, _sender, reply) => {
  fetch(`${APP}/${message.to}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(message.body),
    signal: AbortSignal.timeout(3000),
  })
    .then((response) => (response.ok ? response.json() : null))
    .then(reply)
    .catch(() => reply(null)); // the app is not running
  return true; // the reply comes later
});
