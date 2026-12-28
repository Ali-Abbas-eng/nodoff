// Playlists for saved and downloaded streams. node --test tests/streams.test.mjs
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const { parsePlaylist, rewritePlaylist, rangePlaylist, masterPlaylist, guessEpisode, bestVariant } = require("../app/streams.js");

const MASTER = `#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="English",DEFAULT=YES,URI="audio/en.m3u8"
#EXT-X-STREAM-INF:BANDWIDTH=800000,CODECS="avc1.4d401f,mp4a.40.2",AUDIO="aud"
low/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=1920x1080,AUDIO="aud"
https://cdn.example/high/index.m3u8?token=abc
`;

const MEDIA = `#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MAP:URI="init.mp4"
#EXTINF:10.0,
seg1.m4s
#EXT-X-DISCONTINUITY
#EXTINF:9.5,
#EXT-X-BYTERANGE:1000@0
big.bin
#EXTINF:4,
#EXT-X-BYTERANGE:500
big.bin
#EXT-X-ENDLIST
`;

test("a master playlist: its variants and audio, with absolute addresses", () => {
  const p = parsePlaylist(MASTER, "https://site.example/v/master.m3u8");
  assert.equal(p.master, true);
  assert.deepEqual(p.variants.map((v) => v.url), ["https://site.example/v/low/index.m3u8", "https://cdn.example/high/index.m3u8?token=abc"]);
  assert.equal(bestVariant(p.variants).bandwidth, 3000000);
  assert.deepEqual(p.audio.aud, [{ url: "https://site.example/v/audio/en.m3u8", default: true }]);
  assert.equal(p.encrypted, false);
});

test("a media playlist: segments, durations, byte ranges, the init segment, the end", () => {
  const p = parsePlaylist(MEDIA, "https://site.example/v/index.m3u8");
  assert.equal(p.ended, true);
  assert.equal(p.duration, 23.5);
  assert.equal(p.map.url, "https://site.example/v/init.mp4");
  assert.deepEqual(p.segments.map((s) => [s.duration, s.range, s.discontinuity]), [
    [10, null, false], [9.5, { length: 1000, start: 0 }, true], [4, { length: 500, start: 1000 }, false],
  ]);
});

test("encrypted streams are recognised, so Drowse leaves them alone", () => {
  for (const key of ['#EXT-X-KEY:METHOD=AES-128,URI="k"', '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x"', '#EXT-X-SESSION-KEY:METHOD=SAMPLE-AES,URI="x"']) {
    assert.equal(parsePlaylist(`#EXTM3U\n${key}\n#EXTINF:5,\na.ts\n`, "https://s.example/").encrypted, true, key);
  }
  assert.equal(parsePlaylist("#EXTM3U\n#EXT-X-KEY:METHOD=NONE\n#EXTINF:5,\na.ts\n", "https://s.example/").encrypted, false);
});

test("rewriting sends every address, URI attributes included, through Drowse", () => {
  const out = rewritePlaylist(MEDIA, "https://site.example/v/index.m3u8", (url) => `drowse://x/${encodeURIComponent(url)}`);
  assert.match(out, /#EXT-X-MAP:URI="drowse:\/\/x\/https%3A%2F%2Fsite.example%2Fv%2Finit.mp4"/);
  assert.match(out, /^drowse:\/\/x\/https%3A%2F%2Fsite.example%2Fv%2Fseg1.m4s$/m);
  assert.doesNotMatch(out, /^seg1\.m4s$/m);
  assert.match(out, /#EXT-X-BYTERANGE:1000@0/); // the tags themselves stay
});

test("a downloaded stream's playlist points into its one file, so it can be read back", () => {
  const text = rangePlaylist({ file: "Film.mp4", map: { start: 0, length: 700 }, segments: [
    { duration: 10, start: 700, length: 4000, discontinuity: false }, { duration: 6.25, start: 4700, length: 2500, discontinuity: true },
  ] });
  const back = parsePlaylist(text, "https://library.invalid/Movies/Film/Film.m3u8");
  assert.equal(back.ended, true);
  assert.equal(back.duration, 16.25);
  assert.deepEqual(back.map, { url: "https://library.invalid/Movies/Film/Film.mp4", range: { length: 700, start: 0 } });
  assert.deepEqual(back.segments.map((s) => [s.range, s.discontinuity]), [[{ length: 4000, start: 700 }, false], [{ length: 2500, start: 4700 }, true]]);
  assert.match(text, /#EXT-X-TARGETDURATION:10/);
  const master = parsePlaylist(masterPlaylist({ video: "F.video.m3u8", audio: "F.audio.m3u8", bandwidth: 5, codecs: "avc1" }), "https://l.invalid/a/F.m3u8");
  assert.deepEqual([master.variants[0].url, master.audio.audio[0].url], ["https://l.invalid/a/F.video.m3u8", "https://l.invalid/a/F.audio.m3u8"]);
});

test("which episode a page is about", () => {
  assert.deepEqual(guessEpisode("Watch Dark S02E05 online"), { season: 2, episode: 5 });
  assert.deepEqual(guessEpisode("https://x.example/show/dark/season-1-episode-3"), { season: 1, episode: 3 });
  assert.deepEqual(guessEpisode("Dark 3x08 HD"), { season: 3, episode: 8 });
  assert.equal(guessEpisode("Dark (2017) - free streaming"), null);
});
