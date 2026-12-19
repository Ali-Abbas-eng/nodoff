// Runs inside the site's own page. On Netflix only its player object can seek safely:
// moving the <video> element directly makes Netflix stop with an error.
(() => {
  if (window.__nodoff) return; // already running in this tab
  window.__nodoff = true;
  const youtube = location.hostname.endsWith("youtube.com");
  const shows = new Map(); // movie id -> { showId, show, episode }, or a promise of it
  let lastSent = 0;
  let lastGood = null; // YouTube: the position before an advert started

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

  function readYoutube(video) {
    const id = new URLSearchParams(location.search).get("v");
    if (location.pathname !== "/watch" || !id) return null;
    const advert = Boolean(document.querySelector("#movie_player.ad-showing"));
    if (!advert) lastGood = { id, position: video.currentTime, duration: video.duration || 0 };
    const good = lastGood?.id === id ? lastGood : { position: 0, duration: 0 };
    const details = window.ytInitialPlayerResponse?.videoDetails;
    const title = details?.videoId === id ? details.title : document.title.replace(/ - YouTube$/, "");
    return {
      playing: !video.paused && !video.ended,
      movieId: `yt:${id}`, showId: `yt:${id}`,
      position: good.position, duration: good.duration,
      show: details?.videoId === id ? details.author : "YouTube", episode: title, named: true,
    };
  }

  function read() {
    const video = document.querySelector("video");
    if (!video) return null;
    if (youtube) return readYoutube(video);
    const inAddress = location.pathname.match(/^\/watch\/(\d+)/)?.[1];
    if (!inAddress) return null;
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

  function send() {
    lastSent = Date.now();
    window.postMessage({ nodoff: "state", state: read() }, location.origin);
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || event.data?.nodoff !== "seek") return;
    if (youtube) {
      const video = document.querySelector("video");
      if (video) video.currentTime = event.data.seconds;
    } else {
      player()?.seek(Math.round(event.data.seconds * 1000));
    }
  });

  // Timers slow to once a minute in background tabs, but a playing video keeps firing
  // "timeupdate", so reports keep coming while something plays.
  setInterval(send, 1000);
  document.addEventListener("timeupdate", () => Date.now() - lastSent > 1000 && send(), true);
  for (const name of ["play", "pause", "ended", "emptied"]) document.addEventListener(name, send, true);
  window.addEventListener("pagehide", () => window.postMessage({ nodoff: "state", state: null }, location.origin));
})();
