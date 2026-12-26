// Finding a film or show: what you mean (local AI), what it is (TMDB), and where you can watch it.
const TMDB = process.env.DROWSE_TEST_TMDB || "https://api.themoviedb.org/3";
const IMAGE = "https://image.tmdb.org/t/p/w342";
const NETFLIX = 8; // TMDB's id for Netflix in its list of streaming services

const ASK = `You help someone find a film or TV show they have in mind. They may misspell it, describe it, or name an actor.
Answer with JSON: {"guesses":[{"title":"...","year":1997,"type":"movie" or "tv"}]}, best guess first, at most 5, real titles only.`;

const normal = (text) => String(text ?? "").toLowerCase().normalize("NFKD").replace(/[^\p{L}\p{N}]+/gu, " ").trim();

class Search {
  constructor({ key, ai, region }) {
    this.key = key; // a function returning the TMDB key, or ""
    this.ai = ai;
    this.region = region;
    this.providers = new Map();
  }

  async tmdb(route, params = {}) {
    const key = this.key();
    if (!key) throw new Error("no TMDB key");
    const url = new URL(TMDB + route);
    for (const [k, v] of Object.entries(params)) if (v != null) url.searchParams.set(k, v);
    const bearer = key.length > 40; // a "read access token"; shorter ones are "API keys"
    if (!bearer) url.searchParams.set("api_key", key);
    const response = await fetch(url, { headers: bearer ? { Authorization: `Bearer ${key}` } : {}, signal: AbortSignal.timeout(10000) });
    if (response.status === 401) throw new Error("TMDB did not accept the key");
    if (!response.ok) throw new Error(`TMDB ${response.status}`);
    return response.json();
  }

  async checkKey() {
    await this.tmdb("/configuration");
  }

  card(item, type) {
    type = type ?? item.media_type;
    const date = item.release_date || item.first_air_date || "";
    return {
      tmdb: item.id, type, title: item.title || item.name, original: item.original_title || item.original_name,
      year: date ? Number(date.slice(0, 4)) : null, overview: item.overview || "",
      poster: item.poster_path ? IMAGE + item.poster_path : null, popularity: item.popularity ?? 0,
    };
  }

  async guesses(query) {
    try {
      if (!(await this.ai.status()).ready) return [];
      const { guesses = [] } = await this.ai.ask(ASK, query, { timeout: 45000 });
      return guesses.filter((g) => g?.title).slice(0, 5);
    } catch {
      return []; // without the AI, TMDB's own search still works
    }
  }

  async find(query, { library = [], netflix = [] } = {}) {
    const [direct, guesses] = await Promise.all([
      this.tmdb("/search/multi", { query, include_adult: "false" }).then((r) => r.results ?? []),
      this.guesses(query),
    ]);
    const found = new Map(); // "movie:123" -> card, in order of how likely it is what they meant
    for (const guess of guesses) {
      const type = guess.type === "tv" ? "tv" : "movie";
      const params = { query: guess.title, [type === "tv" ? "first_air_date_year" : "year"]: guess.year || undefined };
      const results = (await this.tmdb(`/search/${type}`, params).catch(() => ({ results: [] }))).results ?? [];
      const top = results[0];
      if (top) found.set(`${type}:${top.id}`, { ...this.card(top, type), why: "ai" });
    }
    for (const item of direct.filter((i) => i.media_type === "movie" || i.media_type === "tv").sort((a, b) => b.popularity - a.popularity)) {
      const key = `${item.media_type}:${item.id}`;
      if (!found.has(key)) found.set(key, this.card(item));
    }
    const cards = [...found.values()].slice(0, 12);
    await Promise.all(cards.map((card) => this.where(card, library, netflix)));
    return cards;
  }

  // Where you can watch it: your Drive library first, then Netflix.
  async where(card, library, netflix) {
    const name = normal(card.title);
    const original = normal(card.original);
    card.inLibrary = library.find((t) => (t.meta?.tmdb === card.tmdb && t.meta?.type === card.type)
      || (!t.meta?.tmdb && [t.meta?.title, t.title.replace(/\(\d{4}\)\s*$/, "")].some((n) => n && [name, original].includes(normal(n)))))?.key ?? null;
    card.watchedOnNetflix = netflix.find((t) => normal(t.title) === name)?.watchId ?? null;
    if (card.inLibrary) return;
    try {
      const key = `${card.type}:${card.tmdb}`;
      if (!this.providers.has(key)) this.providers.set(key, (await this.tmdb(`/${card.type}/${card.tmdb}/watch/providers`)).results ?? {});
      const here = this.providers.get(key)[this.region] ?? {};
      card.onNetflix = (here.flatrate ?? []).some((p) => p.provider_id === NETFLIX);
    } catch {
      card.onNetflix = false;
    }
  }

  // A TV show's seasons and episodes, so a download can be filed under the right ones.
  async episodes(tmdb) {
    const show = await this.tmdb(`/tv/${tmdb}`);
    const seasons = [];
    for (const season of (show.seasons ?? []).filter((s) => s.season_number > 0)) {
      const detail = await this.tmdb(`/tv/${tmdb}/season/${season.season_number}`);
      seasons.push({ number: season.season_number, episodes: (detail.episodes ?? []).map((e) => ({ number: e.episode_number, title: e.name })) });
    }
    return seasons;
  }
}

module.exports = { Search, normal };
