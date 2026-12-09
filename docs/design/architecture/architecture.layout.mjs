// Architecture diagram for Scribe (screen-scribe): one Windows PC, nothing uploaded.
// Drawn by the arch-diagram engine vendored beside this file (render.mjs). This file holds every
// fact and every coordinate; the engine holds none. Facts come from README.md (What you get, Windows
// setup, Configure, Daily use), CLAUDE.md (Architectural Invariants, Tech Stack) and the source in
// scripts/ (settings.py, pipeline.py, media.py, render.py, scribe_page.py, recorder/).
//
// Render (writes docs/architecture.svg and docs/architecture.png):
//   node docs/design/architecture/render.mjs docs/design/architecture/architecture.layout.mjs --out docs --name architecture
// Verify the committed SVG still matches this layout: add --check to the same command.

// Rows inside the two top groups; every card there is 80 high with a 40-pixel gap for labels.
const R = [280, 400, 520];
const P = { x: 282, w: 200 }; // scribe app, left column
const Q = { x: 550, w: 210 }; // scribe app, right column
const WS = { x: 892, w: 200 }; // OBS, left column
const CAP = { x: 1192, w: 210 }; // OBS, right column
const LANE = 516; // vertical lane between the two scribe columns
const RIGHT = 1430; // lane right of the OBS group

export default {
  logos: "./logos",
  ariaLabel:
    "Architecture of Scribe, which records a webinar on one Windows PC and turns it into a transcript without sending anything anywhere. The person watches a webinar window and uses the Scribe page, a snap hotkey or the scribe terminal command. The Scribe app drives OBS Studio over its local WebSocket server. OBS captures the whole screen or one window with desktop audio, records it to a video file, and saves a full-size PNG screenshot of the chosen source each time the person snaps a slide. Everything lands in one session folder with the recording, a bookmarks file, the slide images and the transcript files. After the recording stops, ffmpeg pulls 16 kHz mono audio out of the video, whisper.cpp transcribes it on the Radeon GPU through Vulkan, and a render step places each slide by timestamp into transcript.md. Optional local notes from a local language model are planned, not built. Outside the PC, the only thing is a one-time setup download of tools and models; no cloud calls and no telemetry at run time. A strip along the bottom shows the path from recording to transcript.",

  panels: [
    { x: 20, y: 231, w: 180, h: 400, title: "You", sub: "the person at the PC" },
    { x: 250, y: 60, w: 1200, h: 932, title: "This Windows PC", sub: "everything below runs here; nothing is uploaded" },
    { x: 1480, y: 60, w: 290, h: 280, title: "Outside this PC", sub: "nothing is sent at run time" },
  ],
  groups: [
    { x: 266, y: 236, w: 510, h: 384, label: "Scribe app · Python 3.12" },
    { x: 876, y: 236, w: 542, h: 384, label: "OBS Studio · 30 or newer" },
    { x: 266, y: 810, w: 1168, h: 162, label: "Processing · after the recording stops" },
  ],

  cards: [
    // You.
    { id: "person", x: 30, y: 291, w: 160, h: 76, icon: "user", name: "Person", lines: ["on the PC"] },

    // Scribe app.
    { id: "page", x: P.x, y: R[0], w: P.w, h: 80, icon: "browser", name: "Scribe page", lines: ["local page with", "Start, Snap, Stop"], tech: ["python"] },
    { id: "hotkey", x: P.x, y: R[1], w: P.w, h: 80, icon: "key", name: "Snap hotkey", lines: ["Ctrl+Alt+S default;", "global, Windows only"] },
    { id: "cli", x: P.x, y: R[2], w: P.w, h: 98, icon: "code", name: "scribe record", lines: ["terminal keys:", "Enter, p pauses,", "q stops"], tech: ["python"] },
    { id: "settings", x: Q.x, y: R[0], w: Q.w, h: 80, icon: "lock", name: "Settings", lines: ["settings.json; OBS", "password in keyring"] },
    { id: "rec", x: Q.x, y: R[1], w: Q.w, h: 80, icon: "service", name: "Recorder", lines: ["drives OBS: start,", "pause, stop, snap"], tech: ["python"] },

    // OBS Studio.
    { id: "web", x: CAP.x, y: 120, w: CAP.w, h: 80, icon: "browser", name: "Webinar window", lines: ["browser or Teams,", "slides and sound"] },
    { id: "ws", x: WS.x, y: R[1], w: WS.w, h: 80, icon: "plug", name: "WebSocket server", lines: ["local port 4455,", "password needed"], tech: ["obsstudio"] },
    { id: "cap", x: CAP.x, y: R[0], w: CAP.w, h: 98, icon: "laptop", name: "Capture source", lines: ["whole screen or one", "window, plus", "desktop audio"], tech: ["obsstudio"] },
    { id: "video", x: CAP.x, y: R[1], w: CAP.w, h: 80, icon: "feed", name: "Recording output", lines: ["video and audio as", "one .mkv file"], tech: ["obsstudio"] },
    { id: "shot", x: CAP.x, y: R[2], w: CAP.w, h: 98, icon: "query", name: "Screenshot", lines: ["full-size PNG of", "the chosen", "source"], tech: ["obsstudio"] },

    // Where files land.
    {
      id: "session",
      x: 282,
      y: 668,
      w: 1138,
      h: 98,
      icon: "bucket",
      name: "Session folder",
      lines: [
        "session.json · recording.mp4 · bookmarks.jsonl · slides folder (one PNG per snap)",
        "transcript.srt · .txt · .json · transcript.md; one folder per recording, under Videos\\WebinarScribe",
      ],
    },

    // Processing.
    { id: "ffmpeg", x: 282, y: 854, w: 230, h: 98, icon: "code", name: "ffmpeg", lines: ["pulls 16 kHz mono", "audio out of the", "recording"], tech: ["ffmpeg"] },
    { id: "whisper", x: 600, y: 854, w: 250, h: 98, icon: "model", name: "whisper.cpp", lines: ["built with Vulkan, runs", "on the Radeon GPU;", "large-v3-turbo + VAD"], tech: ["vulkan"] },
    { id: "render", x: 940, y: 854, w: 210, h: 98, icon: "list", name: "Render", lines: ["places each slide by", "timestamp into", "transcript.md"], tech: ["markdown"] },
    { id: "llm", x: 1230, y: 854, w: 190, h: 116, icon: "service", name: "Local notes", lines: ["llama-server, run", "locally; added", "later"], state: "planned", tagPos: "bottom" },

    // Outside the PC.
    { id: "nocloud", x: 1492, y: 120, w: 266, h: 98, icon: "shield", name: "No cloud calls", lines: ["no uploads, no API", "calls and no telemetry", "at run time"] },
    { id: "setup", x: 1492, y: 240, w: 266, h: 80, icon: "cloud", name: "One-time setup", lines: ["tools and models are", "downloaded once"], tech: ["uv"] },
  ],

  edges: [
    // You to the app.
    { points: (c) => [[c.person.r, c.page.cy], [c.page.l, c.page.cy]], label: "clicks", labelAt: [225, 321], labelAnchor: "middle" },
    { points: (c) => [[c.person.cx, c.person.b], [c.person.cx, c.hotkey.cy], [c.hotkey.l, c.hotkey.cy]], label: "snap key", labelAt: [102, 405], labelAnchor: "middle", labelRotate: -90 },
    { points: (c) => [[c.person.cx, c.hotkey.cy], [c.person.cx, c.cli.cy], [c.cli.l, c.cli.cy]], head: true, label: "terminal", labelAt: [225, 552], labelAnchor: "middle" },
    { points: (c) => [[CAP.x + 20, c.web.b], [CAP.x + 20, c.cap.t]], label: "picture, sound", labelAt: [CAP.x + 28, 224] },

    // Inside the Scribe app: three ways in, one Recorder.
    { points: (c) => [[c.page.r, c.page.cy], [LANE, c.page.cy], [LANE, c.rec.t + 22], [c.rec.l, c.rec.t + 22]], label: "start, snap, stop", labelAt: [LANE - 6, 372], labelAnchor: "middle", labelRotate: -90 },
    { points: (c) => [[c.hotkey.r, c.rec.cy], [c.rec.l, c.rec.cy]] },
    { points: (c) => [[c.cli.r, c.cli.cy], [LANE, c.cli.cy], [LANE, c.rec.b - 22], [c.rec.l, c.rec.b - 22]], label: "keys", labelAt: [LANE - 6, 520], labelAnchor: "middle", labelRotate: -90 },
    { points: (c) => [[c.settings.cx, c.settings.b], [c.settings.cx, c.rec.t]], label: "OBS login", labelAt: [Q.x + Q.w / 2 + 8, 386] },

    // The Recorder drives OBS over the local WebSocket.
    { points: (c) => [[c.rec.r, c.rec.cy], [c.ws.l, c.ws.cy]], label: "obs-websocket", labelAt: [826, 432], labelAnchor: "middle" },
    { points: (c) => [[c.ws.r, c.ws.cy], [c.video.l, c.video.cy]], label: "record, pause", labelAt: [1142, 432], labelAnchor: "middle" },
    { points: (c) => [[c.ws.cx, c.ws.t], [c.ws.cx, c.cap.cy], [c.cap.l, c.cap.cy]], label: "pick source", labelAt: [1142, 321], labelAnchor: "middle" },
    { points: (c) => [[c.ws.cx, c.ws.b], [c.ws.cx, c.shot.cy], [c.shot.l, c.shot.cy]], label: "snap", labelAt: [1142, 561], labelAnchor: "middle" },
    { points: (c) => [[c.cap.cx, c.cap.b], [c.cap.cx, c.video.t]], label: "video, audio", labelAt: [CAP.x + CAP.w / 2 + 8, 394] },

    // Everything lands in the session folder.
    { points: (c) => [[c.rec.cx, c.rec.b], [c.rec.cx, c.session.t]], label: "session.json, bookmarks.jsonl", labelAt: [Q.x + Q.w / 2 + 8, 646] },
    { points: (c) => [[c.shot.cx, c.shot.b], [c.shot.cx, c.session.t]], label: "slide PNGs", labelAt: [CAP.x + CAP.w / 2 + 8, 646] },
    { points: (c) => [[c.video.r, c.video.cy], [RIGHT, c.video.cy], [RIGHT, c.session.cy], [c.session.r, c.session.cy]], label: "video file", labelAt: [RIGHT + 11, 560], labelAnchor: "middle", labelRotate: -90 },

    // Processing, in the order it runs.
    { points: (c) => [[c.ffmpeg.cx, c.session.b], [c.ffmpeg.cx, c.ffmpeg.t]], label: "recording.mp4", labelAt: [405, 800] },
    { points: (c) => [[c.ffmpeg.r, c.ffmpeg.cy], [c.whisper.l, c.whisper.cy]], label: "audio.wav", labelAt: [556, 898], labelAnchor: "middle" },
    { points: (c) => [[c.whisper.r, c.whisper.cy], [c.render.l, c.render.cy]], label: "segments", labelAt: [895, 898], labelAnchor: "middle" },
    { points: (c) => [[c.render.cx, c.render.t], [c.render.cx, c.session.b]], label: "transcript.md", labelAt: [1053, 800], back: true }, // written back into the session folder
    { points: (c) => [[c.render.r, c.render.cy], [c.llm.l, c.llm.cy]], dashed: true, label: "transcript", labelAt: [1195, 898], labelAnchor: "middle" },
  ],

  labels: [{ x: 1465, y: 330, text: "nothing leaves this PC at run time", anchor: "middle", rotate: -90 }],

  key: { x: 1480, y: 380, w: 290, groupLabel: "inside one app", states: ["live", "planned"], icons: { live: "laptop" } },

  pipeline: {
    x: 20,
    y: 1030,
    w: 1750,
    title: "From recording to transcript",
    sub: "the same steps for every session; numbers are the order they run in",
    steps: [
      { icon: "laptop", name: "Recording", lines: ["a screen or one window,", "plus desktop audio"] },
      { icon: "query", name: "1 · Slide snaps", lines: ["one PNG per keystroke,", "stamped on the timeline"] },
      { icon: "feed", name: "2 · Stop and remux", lines: ["OBS .mkv copied to", ".mp4, no re-encode"] },
      { icon: "code", name: "3 · Audio", lines: ["ffmpeg writes 16 kHz", "mono audio.wav"] },
      { icon: "model", name: "4 · Transcribe", lines: ["whisper.cpp on the GPU", "(Vulkan), voice filter"] },
      { icon: "list", name: "5 · Render", lines: ["slides placed by", "timestamp"] },
      { icon: "bucket", name: "transcript.md", lines: ["in the session folder,", "ready to paste anywhere"] },
    ],
  },
};
