// Runs inside Netflix's own page, because only its player object can seek safely:
// moving the <video> element directly makes Netflix stop with an error.
(() => {
  const shows = new Map(); // movie id -> { showId, show, episode }, or a promise of it

  function player() {
    try {
      const { videoPlayer } = window.netflix.appContext.state.playerApp.getAPI();
      const ids = videoPlayer.getAllPlayerSessionIds();
      const id = ids.find((name) => String(name).startsWith("watch")) ?? ids[0];
      return id ? videoPlayer.getVideoPlayerBySessionId(id) : null;
    } catch {
      return null;
    }
  }

  function describe(video, movieId) {
    if (!video?.title) return null;
    const about = { showId: String(video.id ?? movieId), show: video.title, episode: "" };
    for (const season of video.seasons ?? []) {
      for (const episode of season.episodes ?? []) {
        if (String(episode.episodeId ?? episode.id) === movieId) {
          about.episode = `S${season.seq}:E${episode.seq} ${episode.title ?? ""}`.trim();
        }
      }
    }
    return about;
  }

  async function lookUp(movieId) {
    const url = `/nq/website/memberapi/release/metadata?movieid=${encodeURIComponent(movieId)}`;
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`metadata ${response.status}`);
    return describe((await response.json()).video, movieId);
  }

  function about(movieId) {
    const known = shows.get(movieId);
    if (known && !known.pending && (known.showId || Date.now() < known.retryAt)) return known;
    if (!known?.pending) {
      shows.set(movieId, { pending: true });
      lookUp(movieId)
        .catch(() => null)
        .then((found) => shows.set(movieId, found ?? { failed: true, retryAt: Date.now() + 30000 }));
    }
    return null;
  }

  function read() {
    const inAddress = location.pathname.match(/^\/watch\/(\d+)/)?.[1];
    const video = document.querySelector("video");
    if (!inAddress || !video) return null;
    const active = player();
    let movieId = inAddress;
    let position = video.currentTime;
    let duration = video.duration || 0;
    try {
      if (active) {
        movieId = String(active.getMovieId?.() ?? inAddress);
        position = active.getCurrentTime() / 1000;
        duration = active.getDuration() / 1000;
      }
    } catch {
      // keep what the <video> element says
    }
    const info = about(movieId);
    return {
      playing: !video.paused && !video.ended,
      movieId,
      position: Number.isFinite(position) ? position : 0,
      duration: Number.isFinite(duration) ? duration : 0,
      showId: info?.showId ?? "",
      show: info?.show ?? "",
      episode: info?.episode ?? "",
      named: Boolean(info),
    };
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || event.data?.nodoff !== "seek") return;
    player()?.seek(Math.round(event.data.seconds * 1000));
  });

  setInterval(() => window.postMessage({ nodoff: "state", state: read() }, location.origin), 1000);
})();
