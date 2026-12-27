// The local AI: Ollama, run by Drowse on its own port, loaded only while needed.
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const MODEL = process.env.DROWSE_MODEL || "qwen2.5vl:7b";
const PORT = 47618;
const HOST = `http://127.0.0.1:${PORT}`;
const KEEP = "90s"; // then it leaves the graphics card to speech recognition

class AI {
  constructor({ data }) {
    this.exe = process.env.DROWSE_OLLAMA || path.join(data, "bin", "ollama", "ollama.exe");
    this.models = process.env.DROWSE_OLLAMA_MODELS || path.join(data, "models", "ollama");
    this.child = null;
    this.pulling = null;
    this.progress = null; // while the model downloads: { done, total }
  }

  installed() {
    return fs.existsSync(this.exe);
  }

  async up() {
    try { return (await fetch(`${HOST}/api/version`, { signal: AbortSignal.timeout(1500) })).ok; } catch { return false; }
  }

  async start() {
    if (!this.installed()) throw new Error("The local AI is not installed");
    if (await this.up()) return;
    if (!this.child) {
      fs.mkdirSync(this.models, { recursive: true });
      this.child = spawn(this.exe, ["serve"], {
        windowsHide: true, stdio: "ignore",
        env: { ...process.env, OLLAMA_HOST: `127.0.0.1:${PORT}`, OLLAMA_MODELS: this.models, OLLAMA_KEEP_ALIVE: KEEP, OLLAMA_NOPRUNE: "1" },
      });
      this.child.on("exit", () => { this.child = null; });
    }
    for (let i = 0; i < 60; i += 1) {
      if (await this.up()) return;
      await new Promise((r) => setTimeout(r, 250));
    }
    throw new Error("The local AI did not start");
  }

  stop() {
    this.child?.kill();
    this.child = null;
  }

  async hasModel() {
    await this.start();
    const { models = [] } = await (await fetch(`${HOST}/api/tags`)).json();
    return models.some((m) => m.name === MODEL || m.model === MODEL);
  }

  // The model is several gigabytes; it downloads once, in the background.
  pull() {
    this.pulling ??= (async () => {
      await this.start();
      const response = await fetch(`${HOST}/api/pull`, { method: "POST", body: JSON.stringify({ model: MODEL, stream: true }) });
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        rest += decoder.decode(value, { stream: true });
        const lines = rest.split("\n");
        rest = lines.pop();
        for (const line of lines.filter(Boolean)) {
          const event = JSON.parse(line);
          if (event.error) throw new Error(event.error);
          if (event.total) this.progress = { done: event.completed ?? 0, total: event.total };
        }
      }
      this.progress = null;
    })().finally(() => { this.pulling = null; });
    return this.pulling;
  }

  async status() {
    if (!this.installed()) return { ready: false, reason: "not installed" };
    try {
      if (this.progress) return { ready: false, downloading: this.progress };
      return { ready: await this.hasModel() };
    } catch (error) {
      return { ready: false, reason: error.message };
    }
  }

  // A question with a JSON answer. Images (PNG, base64) can go with it for the vision model.
  async ask(system, prompt, { images, timeout = 60000 } = {}) {
    await this.start();
    const response = await fetch(`${HOST}/api/chat`, {
      method: "POST", signal: AbortSignal.timeout(timeout),
      body: JSON.stringify({
        model: MODEL, stream: false, format: "json", keep_alive: KEEP, options: { temperature: 0.1 },
        messages: [{ role: "system", content: system }, { role: "user", content: prompt, ...(images ? { images } : {}) }],
      }),
    });
    if (!response.ok) throw new Error(`AI ${response.status}`);
    const { message } = await response.json();
    return JSON.parse(message.content);
  }
}

module.exports = { AI, MODEL };
