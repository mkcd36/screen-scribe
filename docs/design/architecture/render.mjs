#!/usr/bin/env node
// arch-diagram engine: card-and-panel architecture diagrams in a cloud-console style.
// White cards (icon, bold name, grey detail lines, optional tech-logo row, state tag) sit in light
// panels, joined by labelled arrows, with an optional key and an optional pipeline strip.
// This file holds no project facts. A diagram is a layout module (see SKILL.md and examples/).
//
// Usage:
//   node render.mjs <layout.mjs> [--out <dir>] [--name <base>] [--logos <dir>] [--no-png]
//                   [--page <out.html>] [--check] [--forbid <file>]
//   --check   render in memory and exit 1 if <out>/<name>.svg differs (the drift test)
//   --forbid  a file of private names, one per line (never committed); any match fails the render
//
// Vendor a copy of this file (and page.mjs) into a consuming repo so its CI can run the drift test.
export const ENGINE_VERSION = "1.3.0";

import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
export const SHARED_LOGOS = join(here, "logos");

export const THEME = {
  font: "Roboto, 'Helvetica Neue', Helvetica, Arial, sans-serif",
  ink: "#202124",
  sub: "#5f6368",
  edge: "#80868b",
  cardLine: "#dadce0",
  panel: "#f1f3f4",
  panelLine: "#e3e5e8",
  accent: "#F38020", // group outline and its label
  accentInk: "#c25e00",
  amber: "#b06000",
  amberBg: "#fef7e0",
  planLine: "#9aa0a6",
};

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
// Rough text width. Deliberately generous so a label that passes fits in every common sans font.
export const est = (text, size, bold = false) => String(text).length * size * (bold ? 0.56 : 0.47);

// ---------- Drawn glyphs: 24 by 24, flat, two or three tones ----------
const B1 = "#4285F4";
const B2 = "#669DF6";
const B3 = "#AECBFA";
const OR = "#F38020";
const OR2 = "#FAAE40";
const GR = "#34A853";
const RD = "#EA4335";
const YL = "#FBBC04";
const GY = "#80868b";
const INK = "#202124";
export const GLYPHS = {
  browser: `<rect x="2.5" y="4" width="19" height="16" rx="2" fill="none" stroke="${B1}" stroke-width="2"/><path d="M2.5 8.5h19" stroke="${B1}" stroke-width="2"/><circle cx="5.5" cy="6.3" r=".9" fill="${B1}"/><circle cx="8.3" cy="6.3" r=".9" fill="${B2}"/>`,
  bank: `<path d="M12 2.8l9 4.6H3z" fill="${B1}"/><rect x="5" y="9" width="2.6" height="8" fill="${B2}"/><rect x="10.7" y="9" width="2.6" height="8" fill="${B2}"/><rect x="16.4" y="9" width="2.6" height="8" fill="${B2}"/><rect x="3" y="18.3" width="18" height="2.6" rx=".6" fill="${B1}"/>`,
  chart: `<path d="M3 19l5.5-6 4 3.5L21 6.5" fill="none" stroke="${B1}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><path d="M16 6.5h5v5" fill="none" stroke="${GR}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`,
  feed: `<circle cx="6" cy="18" r="2.2" fill="${B1}"/><path d="M4 11a9 9 0 0 1 9 9" fill="none" stroke="${B2}" stroke-width="2.4" stroke-linecap="round"/><path d="M4 4a16 16 0 0 1 16 16" fill="none" stroke="${B1}" stroke-width="2.4" stroke-linecap="round"/>`,
  list: `<circle cx="5" cy="6" r="1.8" fill="${B1}"/><circle cx="5" cy="12" r="1.8" fill="${GR}"/><circle cx="5" cy="18" r="1.8" fill="${YL}"/><path d="M9 6h11M9 12h11M9 18h7" stroke="${B2}" stroke-width="2.4" stroke-linecap="round"/>`,
  upload: `<path d="M12 15V4M7.5 8.5L12 4l4.5 4.5" fill="none" stroke="${GY}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 15v4.5h16V15" fill="none" stroke="${GY}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`,
  shield: `<path d="M12 2.5l7.5 3v6c0 4.8-3.2 8.4-7.5 10-4.3-1.6-7.5-5.2-7.5-10v-6z" fill="${OR}"/><path d="M8.5 12l2.5 2.5 4.5-5" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>`,
  clock: `<circle cx="12" cy="12" r="8.5" fill="none" stroke="${B1}" stroke-width="2.5"/><path d="M12 7v5.5l3.5 2" fill="none" stroke="${RD}" stroke-width="2.2" stroke-linecap="round"/>`,
  plug: `<rect x="3" y="9" width="7" height="6" rx="1.5" fill="${B1}"/><rect x="14" y="9" width="7" height="6" rx="1.5" fill="${B2}"/><path d="M10 12h4" stroke="${B1}" stroke-width="2"/><path d="M1.5 12H3M21 12h1.5" stroke="${B2}" stroke-width="2"/>`,
  query: `<circle cx="10.5" cy="10.5" r="6" fill="none" stroke="${B1}" stroke-width="2.5"/><path d="M15 15l5.5 5.5" stroke="${B2}" stroke-width="2.8" stroke-linecap="round"/>`,
  coins: `<ellipse cx="12" cy="6.5" rx="7.5" ry="3" fill="${B1}"/><path d="M4.5 6.5v5c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-5" fill="${B2}"/><path d="M4.5 11.5v5c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-5" fill="${B3}"/>`,
  pie: `<path d="M12 3a9 9 0 1 0 9 9h-9z" fill="${B1}"/><path d="M14 1.5a8.5 8.5 0 0 1 8.5 8.5H14z" fill="${GR}"/>`,
  candles: `<path d="M6 3v18M12 5v14M18 2v16" stroke="${GY}" stroke-width="1.6"/><rect x="4" y="7" width="4" height="9" rx=".8" fill="${GR}"/><rect x="10" y="9" width="4" height="6" rx=".8" fill="${RD}"/><rect x="16" y="5" width="4" height="9" rx=".8" fill="${GR}"/>`,
  db: `<ellipse cx="12" cy="5.5" rx="8" ry="3" fill="${OR}"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13c0 1.7-3.6 3-8 3s-8-1.3-8-3z" fill="${OR2}"/><path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" fill="none" stroke="#fff" stroke-width="1.4"/>`,
  bucket: `<path d="M3.5 6h17l-2 14.5h-13z" fill="${OR2}"/><rect x="2.5" y="3.5" width="19" height="4" rx="1" fill="${OR}"/><path d="M9 11.5h6" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>`,
  key: `<circle cx="8" cy="12" r="4.5" fill="none" stroke="${OR}" stroke-width="2.6"/><path d="M12.5 12H21M18 12v3.5M15.5 12v2.5" stroke="${OR}" stroke-width="2.6" stroke-linecap="round"/>`,
  logs: `<rect x="4" y="2.5" width="16" height="19" rx="2" fill="none" stroke="${GY}" stroke-width="2"/><path d="M8 8h8M8 12h8M8 16h5" stroke="${B2}" stroke-width="2" stroke-linecap="round"/>`,
  pulse: `<path d="M2 12h4.5l2.5-6 4 12 3-8 1.8 2H22" fill="none" stroke="${GR}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`,
  bell: `<path d="M12 3a6 6 0 0 0-6 6v4.5L4 17h16l-2-3.5V9a6 6 0 0 0-6-6z" fill="${B1}"/><path d="M9.5 19a2.5 2.5 0 0 0 5 0" fill="${B2}"/>`,
  phone: `<rect x="6.5" y="2" width="11" height="20" rx="2.2" fill="none" stroke="${INK}" stroke-width="2"/><circle cx="12" cy="18.3" r="1.1" fill="${INK}"/>`,
  laptop: `<rect x="4.5" y="5" width="15" height="10.5" rx="1.2" fill="none" stroke="${INK}" stroke-width="2"/><path d="M2 18.5h20" stroke="${INK}" stroke-width="2.2" stroke-linecap="round"/>`,
  model: `<path d="M12 2C12.6 7.5 16.5 11.4 22 12 16.5 12.6 12.6 16.5 12 22 11.4 16.5 7.5 12.6 2 12 7.5 11.4 11.4 7.5 12 2Z" fill="#9B72CB"/>`,
  service: `<path d="M4 5l7 7-7 7" fill="none" stroke="${OR}" stroke-width="3" stroke-linejoin="round"/><path d="M12 5l7 7-7 7" fill="none" stroke="${OR2}" stroke-width="3" stroke-linejoin="round"/>`,
  user: `<circle cx="12" cy="8" r="4.2" fill="${B1}"/><path d="M3.8 21c.6-4.6 4-7.2 8.2-7.2s7.6 2.6 8.2 7.2z" fill="${B2}"/>`,
  server: `<rect x="3" y="3.5" width="18" height="7" rx="1.6" fill="${B1}"/><rect x="3" y="13.5" width="18" height="7" rx="1.6" fill="${B2}"/><circle cx="7" cy="7" r="1.1" fill="#fff"/><circle cx="7" cy="17" r="1.1" fill="#fff"/>`,
  cloud: `<path d="M7 19a5 5 0 0 1-.6-10A6.5 6.5 0 0 1 19 9.6 4.7 4.7 0 0 1 18 19z" fill="${B3}" stroke="${B1}" stroke-width="1.8" stroke-linejoin="round"/>`,
  queue: `<rect x="2.5" y="8" width="5" height="8" rx="1.2" fill="${B1}"/><rect x="9.5" y="8" width="5" height="8" rx="1.2" fill="${B2}"/><rect x="16.5" y="8" width="5" height="8" rx="1.2" fill="${B3}"/>`,
  lock: `<rect x="4.5" y="10.5" width="15" height="10.5" rx="2" fill="${OR}"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" fill="none" stroke="${OR}" stroke-width="2.4"/><circle cx="12" cy="15.5" r="1.6" fill="#fff"/>`,
  globe: `<circle cx="12" cy="12" r="9" fill="none" stroke="${B1}" stroke-width="2"/><path d="M3 12h18M12 3c2.8 3 2.8 15 0 18M12 3c-2.8 3-2.8 15 0 18" fill="none" stroke="${B2}" stroke-width="1.6"/>`,
  mail: `<rect x="2.5" y="5" width="19" height="14" rx="2" fill="none" stroke="${B1}" stroke-width="2"/><path d="M3 6.5l9 6.5 9-6.5" fill="none" stroke="${B2}" stroke-width="2" stroke-linejoin="round"/>`,
  code: `<path d="M8.5 7L3.5 12l5 5M15.5 7l5 5-5 5" fill="none" stroke="${B1}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/><path d="M13.5 4.5l-3 15" stroke="${B2}" stroke-width="2.2" stroke-linecap="round"/>`,
};
// Older names kept so layouts written against the first version still render.
GLYPHS.broker = GLYPHS.chart;
GLYPHS.worker = GLYPHS.service;

// ---------- Logo lookup: project folders first, then the shared folder ----------
const LOGO_TYPES = { svg: "image/svg+xml", png: "image/png" };
function logoHref(slug, dirs) {
  for (const dir of dirs) {
    for (const ext of Object.keys(LOGO_TYPES)) {
      const file = join(dir, `${slug}.${ext}`);
      if (existsSync(file)) return `data:${LOGO_TYPES[ext]};base64,${readFileSync(file).toString("base64")}`;
    }
  }
  throw new Error(`icon "${slug}" is neither a drawn glyph nor a logo file in: ${dirs.join(", ")}`);
}

// ---------- The diagram builder ----------
// Every drawing call records its bounds so the canvas can size itself and the checks can run.
export function createDiagram({ logoDirs = [], theme = {} } = {}) {
  const T = { ...THEME, ...theme };
  const dirs = [...logoDirs, SHARED_LOGOS];
  const layers = { panel: [], group: [], card: [], edge: [], label: [] };
  const problems = { tooWide: [], tooTall: [], overlaps: [], collisions: [], clockTimes: [], forbidden: [], backwards: [] };
  const textBoxes = [];
  // Free text (labels, headings, group labels) must not overlap other free text or a card.
  const placeText = (text, x, y, size, anchor = "start", rotate = 0, bold = false) => {
    const w = est(text, size, bold);
    const x0 = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x;
    let b = { l: x0, r: x0 + w, t: y - size * 0.8, b: y + size * 0.25 };
    if (rotate) b = { l: x - size * 0.8, r: x + size * 0.25, t: y - (b.r - x), b: y - (b.l - x) };
    if (text) textBoxes.push({ ...b, text });
  };
  const texts = [];
  const cardBoxes = [];
  let maxX = 0;
  let maxY = 0;
  const grow = (x, y) => {
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  };
  const say = (text) => {
    texts.push(String(text));
    return esc(text);
  };

  function iconSvg(name, x, y, size) {
    if (GLYPHS[name]) return `<svg x="${x}" y="${y}" width="${size}" height="${size}" viewBox="0 0 24 24">${GLYPHS[name]}</svg>`;
    return `<image x="${x}" y="${y}" width="${size}" height="${size}" href="${logoHref(name, dirs)}"/>`;
  }

  function panel({ x, y, w, h, title, sub }) {
    grow(x + w, y + h);
    const L = layers.panel;
    L.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="12" fill="${T.panel}" stroke="${T.panelLine}"/>`);
    if (title) L.push(`<text x="${x + 18}" y="${y + 28}" font-size="16" font-weight="700" fill="${T.ink}">${say(title)}</text>`);
    if (sub) L.push(`<text x="${x + 18}" y="${y + 48}" font-size="13" fill="${T.sub}">${say(sub)}</text>`);
    if (title && est(title, 16, true) + 36 > w) problems.tooWide.push(title);
    if (sub && est(sub, 13) + 36 > w) problems.tooWide.push(sub);
    return box(x, y, w, h);
  }

  // A dashed outline around cards that run as one unit (one process, one deployable).
  function group({ x, y, w, h, label: text }) {
    grow(x + w, y + h);
    layers.group.push(`<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="10" fill="none" stroke="${T.accent}" stroke-width="1.6" stroke-dasharray="7 5"/>`);
    if (text) {
      layers.group.push(`<text x="${x + w - 16}" y="${y + 21}" font-size="13.5" font-weight="700" fill="${T.accentInk}" text-anchor="end">${say(text)}</text>`);
      placeText(text, x + w - 16, y + 21, 13.5, "end", 0, true);
      if (est(text, 13.5, true) + 32 > w) problems.tooWide.push(text);
    }
    return box(x, y, w, h);
  }

  // Small capitals over a column of cards.
  function heading({ x, y, text }) {
    placeText(String(text).toUpperCase(), x, y, 12.5, "start", 0, true);
    layers.label.push(`<text x="${x}" y="${y}" font-size="12.5" font-weight="700" fill="${T.sub}" letter-spacing=".04em">${say(String(text).toUpperCase())}</text>`);
  }

  // state: "live" (solid), "built" (solid, amber "built, not live" tag), "planned" (dashed, grey tag).
  // tagPos "bottom" moves the state tag to the bottom-right corner, for a card too narrow to hold its
  // name and the tag on one row.
  function card({ id, x, y, w, h, icon, name, lines = [], tech = [], state = "live", tag, tagPos = "top", check = true }) {
    if (!["live", "built", "planned"].includes(state)) throw new Error(`card ${id ?? name}: unknown state "${state}"`);
    grow(x + w, y + h);
    const L = layers.card;
    const planned = state === "planned";
    L.push(
      `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="8" fill="#ffffff" stroke="${planned ? T.planLine : T.cardLine}" stroke-width="${planned ? 1.4 : 1}"${planned ? ' stroke-dasharray="6 4"' : ' filter="url(#lift)"'}/>`,
    );
    if (icon) L.push(iconSvg(icon, x + 14, y + 16, 26));
    const tx = x + (icon ? 52 : 16);
    const tagText = tag ?? (state === "built" ? "built, not live" : planned ? "planned" : "");
    const tagW = tagText ? est(tagText, 11.5) + 16 : 0;
    // The name shares its row with the tag.
    const tagTop = tagPos !== "bottom";
    if (tx - x + est(name, 15, true) > w - 8 - (tagW && tagTop ? tagW + 6 : 0)) problems.tooWide.push(name);
    L.push(`<text x="${tx}" y="${y + 33}" font-size="15" font-weight="700" fill="${T.ink}">${say(name)}</text>`);
    const techW = tech.length ? tech.length * 22 + 6 : 0;
    lines.forEach((text, i) => {
      const ly = y + 54 + i * 18;
      // The last line shares the bottom row with the tech logos when they would collide.
      const lowRow = ly > y + h - 30;
      const reserve = (techW && lowRow ? techW : 0) + (tagW && !tagTop && lowRow ? tagW + 6 : 0);
      if (tx - x + est(text, 13) > w - 8 - reserve) problems.tooWide.push(text);
      if (ly > y + h - 2) problems.tooTall.push(`${name}: "${text}"`);
      L.push(`<text x="${tx}" y="${ly}" font-size="13" fill="${T.sub}">${say(text)}</text>`);
    });
    if (tech.length) {
      const size = 16;
      let lx = x + w - 12 - tech.length * (size + 6) + 6;
      for (const slug of tech) {
        L.push(iconSvg(slug, lx, y + h - size - 10, size));
        lx += size + 6;
      }
    }
    if (tagText) {
      const ty = tagTop ? y + 8 : y + h - 27;
      L.push(`<rect x="${x + w - tagW - 8}" y="${ty}" width="${tagW}" height="19" rx="9.5" fill="${planned ? T.panel : T.amberBg}"/>`);
      L.push(`<text x="${x + w - 8 - tagW / 2}" y="${ty + 13.5}" font-size="11.5" font-weight="600" fill="${planned ? T.sub : T.amber}" text-anchor="middle">${say(tagText)}</text>`);
    }
    const b = box(x, y, w, h);
    if (check) {
      for (const o of cardBoxes) if (b.l < o.r && o.l < b.r && b.t < o.b && o.t < b.b) problems.overlaps.push(`${name} overlaps ${o.name}`);
      cardBoxes.push({ ...b, name });
    }
    return b;
  }

  function line(points, { head = true, dashed = false } = {}) {
    for (const [px, py] of points) grow(px, py);
    const d = points.map(([px, py], i) => `${i ? "L" : "M"}${px},${py}`).join(" ");
    layers.edge.push(`<path d="${d}" fill="none" stroke="${T.edge}" stroke-width="1.6"${dashed ? ' stroke-dasharray="6 4"' : ""}${head ? ' marker-end="url(#ah)"' : ""}/>`);
  }

  // A grey label with a white halo so it reads over a line or a panel. rotate: degrees (-90 for a
  // label that runs up a vertical line).
  function label({ x, y, text, anchor = "start", rotate = 0 }) {
    placeText(text, x, y, 12.5, anchor, rotate);
    const at = rotate ? `transform="translate(${x} ${y}) rotate(${rotate})"` : `x="${x}" y="${y}"`;
    layers.label.push(
      `<text ${at} font-size="12.5" fill="${T.sub}" text-anchor="${anchor}" stroke="#ffffff" stroke-width="4" stroke-linejoin="round" paint-order="stroke">${say(text)}</text>`,
    );
  }

  // Route an edge between two card boxes when no points are given: straight when they share a
  // vertical or horizontal band, else one elbow (across, then up or down).
  function route(a, b, { x, y } = {}) {
    const ox = [Math.max(a.l, b.l), Math.min(a.r, b.r)];
    const oy = [Math.max(a.t, b.t), Math.min(a.b, b.b)];
    if (oy[0] < oy[1]) {
      const yy = y ?? (oy[0] + oy[1]) / 2;
      return a.r <= b.l ? [[a.r, yy], [b.l, yy]] : [[a.l, yy], [b.r, yy]];
    }
    if (ox[0] < ox[1]) {
      const xx = x ?? (ox[0] + ox[1]) / 2;
      return a.b <= b.t ? [[xx, a.b], [xx, b.t]] : [[xx, a.t], [xx, b.b]];
    }
    const yy = y ?? a.cy;
    const fromX = b.cx > a.cx ? a.r : a.l;
    const xx = x ?? b.cx;
    return [[fromX, yy], [xx, yy], [xx, b.cy > a.cy ? b.t : b.b]];
  }

  // Place a label on the longest segment: above a horizontal one, beside a vertical one.
  function autoLabel(points, text, rotate) {
    let best = 0;
    let len = -1;
    for (let i = 0; i < points.length - 1; i++) {
      const l = Math.abs(points[i + 1][0] - points[i][0]) + Math.abs(points[i + 1][1] - points[i][1]);
      if (l > len) [best, len] = [i, l];
    }
    const [[x1, y1], [x2, y2]] = [points[best], points[best + 1]];
    if (y1 === y2) return label({ x: (x1 + x2) / 2, y: y1 - 8, text, anchor: "middle" });
    if (rotate) return label({ x: x1 - 4, y: (y1 + y2) / 2, text, anchor: "middle", rotate: -90 });
    return label({ x: x1 + 8, y: (y1 + y2) / 2 + 4, text });
  }

  function edge(e, boxes) {
    let pts = typeof e.points === "function" ? e.points(boxes) : e.points;
    if (!pts) {
      const a = boxes[e.from];
      const b = boxes[e.to];
      if (!a || !b) throw new Error(`edge ${e.from} -> ${e.to}: unknown card id`);
      pts = route(a, b, e);
    }
    line(pts, { head: e.head ?? true, dashed: e.dashed ?? false });
    // Flow reads left to right, wrapping top to bottom like text. An arrow that ends left of where it
    // starts in the same row (a drop of 40 pixels or more is a wrap to the next row), or one that
    // runs straight up, is a read or return flow: it must be dashed or marked back: true. Up and to the
    // right (a fan-out to the next column) still reads left to right.
    const [sx, sy] = pts[0];
    const [ex, ey] = pts[pts.length - 1];
    const backward = (ex - sx < -20 && ey - sy < 40) || (Math.abs(ex - sx) <= 20 && ey - sy < -40);
    if ((e.head ?? true) && backward && !e.dashed && !e.back) {
      problems.backwards.push(`${e.from ?? "points"} -> ${e.to ?? "edge"}${e.label ? ` ("${e.label}")` : ""}`);
    }
    if (e.label) {
      if (e.labelAt) label({ x: e.labelAt[0], y: e.labelAt[1], text: e.label, anchor: e.labelAnchor ?? "start", rotate: e.labelRotate ?? 0 });
      else autoLabel(pts, e.label, e.labelRotate);
    }
  }

  // The key: the three card states, the group outline (when the diagram has one) and an arrow.
  function key({ x, y, w, groupLabel, states = ["live", "planned", "built"], flowLabel = "data or request flow", icons = {} }) {
    const ic = { live: "server", planned: "upload", built: "model", ...icons };
    const half = (w - 40) / 2;
    const rows = [];
    let ry = y + 44;
    const live = states.includes("live");
    const planned = states.includes("planned");
    if (live || planned) {
      if (live) card({ x: x + 14, y: ry, w: planned ? half : w - 28, h: 56, icon: ic.live, name: "Live", check: false });
      if (planned) card({ x: live ? x + 26 + half : x + 14, y: ry, w: live ? half : w - 28, h: 56, icon: ic.planned, name: "Planned", state: "planned", tag: "", check: false });
      ry += 68;
    }
    if (states.includes("built")) {
      card({ x: x + 14, y: ry, w: w - 28, h: 56, icon: ic.built, name: "Built, not yet live", state: "built", tag: "", check: false });
      ry += 72;
    }
    const arrowFrom = groupLabel ? x + 14 + half + 20 : x + 14;
    if (groupLabel) {
      group({ x: x + 14, y: ry, w: half, h: 40 });
      layers.group.push(`<text x="${x + 14 + half / 2}" y="${ry + 25}" font-size="13" fill="${T.accentInk}" text-anchor="middle">${say(groupLabel)}</text>`);
      if (est(groupLabel, 13) + 16 > half) problems.tooWide.push(groupLabel);
    }
    line([[arrowFrom, ry + 20], [x + w - 20, ry + 20]]);
    label({ x: (arrowFrom + x + w - 20) / 2, y: ry + 56, text: flowLabel, anchor: "middle" });
    rows.push(ry);
    const h = ry + 76 - y;
    panel({ x, y, w, h, title: "Key" });
    return box(x, y, w, h);
  }

  // A strip of steps left to right, joined by arrows: how one item moves through the system.
  function pipeline({ x, y, w, title, sub, steps, cardH = 96, gap = 32 }) {
    const h = 62 + cardH + 18;
    panel({ x, y, w, h, title, sub });
    const n = steps.length;
    const sw = (w - 24 - gap * (n - 1)) / n;
    steps.forEach((s, i) => {
      const sx = x + 12 + i * (sw + gap);
      card({ x: sx, y: y + 62, w: sw, h: cardH, icon: s.icon, name: s.name, lines: s.lines ?? [], state: s.state ?? "live", check: false });
      if (i < n - 1) line([[sx + sw + 2, y + 62 + cardH / 2], [sx + sw + gap - 2, y + 62 + cardH / 2]]);
    });
    return box(x, y, w, h);
  }

  function toSvg({ ariaLabel, width, height, margin = 20, forbid = [] }) {
    const W = width ?? Math.ceil(maxX + margin);
    const H = height ?? Math.ceil(maxY + margin);
    // Frequencies, not clock times: a clock time on a diagram goes stale when the cron is retimed.
    const clock = /\b([01]?\d|2[0-3]):[0-5]\d\b|\bUTC\b|\b\d{1,2}\s?(am|pm)\b/i;
    for (const t of [...texts, ariaLabel ?? ""]) {
      if (clock.test(t)) problems.clockTimes.push(t);
      for (const f of forbid) if (f && t.toLowerCase().includes(f.toLowerCase())) problems.forbidden.push(`"${t}" names a forbidden term`);
    }
    const hit = (a, b) => a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b;
    textBoxes.forEach((a, i) => {
      for (const b of textBoxes.slice(i + 1)) if (hit(a, b)) problems.collisions.push(`"${a.text}" overlaps "${b.text}"`);
      for (const c of cardBoxes) if (hit(a, c)) problems.collisions.push(`"${a.text}" overlaps card ${c.name}`);
    });
    if (!ariaLabel) throw new Error("layout needs an ariaLabel: one paragraph a screen reader can read instead of the picture");
    const head = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" font-family="${T.font}" role="img" aria-label="${esc(ariaLabel)}">
<defs>
  <marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 Z" fill="${T.edge}"/></marker>
  <filter id="lift" x="-5%" y="-5%" width="110%" height="120%"><feDropShadow dx="0" dy="1" stdDeviation="1.2" flood-color="#3c4043" flood-opacity="0.12"/></filter>
</defs>
<rect width="${W}" height="${H}" fill="#ffffff"/>`;
    const body = [...layers.panel, ...layers.group, ...layers.card, ...layers.edge, ...layers.label].join("\n");
    return { svg: `${head}\n${body}\n</svg>\n`, width: W, height: H };
  }

  return { panel, group, heading, card, line, label, key, pipeline, edge, toSvg, problems, theme: T };
}

const box = (x, y, w, h) => ({ l: x, r: x + w, t: y, b: y + h, cx: x + w / 2, cy: y + h / 2, w, h });

// ---------- Layout modules ----------
// A layout module's default export (an object, or a function returning one):
//   { ariaLabel, width?, height?, logos?, theme?,
//     panels: [{x,y,w,h,title,sub}], groups: [{x,y,w,h,label}], headings: [{x,y,text}],
//     cards: [{id,x,y,w,h,icon,name,lines,tech,state,tag}],
//     edges: [{from,to,label,dashed,back,head,x,y,labelAt,labelAnchor,labelRotate} | {points,...}],
//     labels: [{x,y,text,anchor,rotate}], key: {x,y,w,groupLabel}, pipeline: {x,y,w,title,sub,steps},
//     extra(d, boxes) }   // escape hatch for anything else, drawn last
export function renderLayout(layout, { layoutDir = process.cwd(), logoDirs = [], forbid = [] } = {}) {
  const L = typeof layout === "function" ? layout() : layout;
  const dirs = [...logoDirs];
  if (L.logos) dirs.push(isAbsolute(L.logos) ? L.logos : resolve(layoutDir, L.logos));
  const d = createDiagram({ logoDirs: dirs, theme: L.theme });
  for (const p of L.panels ?? []) d.panel(p);
  for (const g of L.groups ?? []) d.group(g);
  for (const h of L.headings ?? []) d.heading(h);
  const boxes = {};
  for (const c of L.cards ?? []) {
    const b = d.card(c);
    if (c.id) {
      if (boxes[c.id]) throw new Error(`duplicate card id "${c.id}"`);
      boxes[c.id] = b;
    }
  }
  if (L.pipeline) d.pipeline(L.pipeline);
  if (L.key) d.key(L.key);
  for (const e of L.edges ?? []) d.edge(e, boxes);
  for (const l of L.labels ?? []) d.label(l);
  if (L.extra) L.extra(d, boxes);
  const out = d.toSvg({ ariaLabel: L.ariaLabel, width: L.width, height: L.height, forbid });
  const failed = Object.entries(d.problems).filter(([, v]) => v.length);
  return { ...out, problems: d.problems, failed };
}

export function formatProblems(failed) {
  const what = {
    tooWide: "text too wide for its card or panel",
    tooTall: "lines run past the bottom of the card (make the card taller)",
    overlaps: "cards overlap",
    collisions: "a label, heading or group label overlaps other text or a card (move it)",
    clockTimes: "clock times (write a frequency: daily, weekly, every 5 minutes)",
    forbidden: "private names",
    backwards: "arrow runs right to left or upward (reorder so the flow reads left to right, or mark a read or return flow dashed: true or back: true)",
  };
  return failed.map(([k, v]) => `${what[k]}:\n  ${v.join("\n  ")}`).join("\n");
}

// ---------- PNG export through headless Chrome at 2x ----------
export function findBrowser() {
  if (process.env.PUPPETEER_EXECUTABLE_PATH) return process.env.PUPPETEER_EXECUTABLE_PATH;
  const cache = join(homedir(), ".cache", "puppeteer", "chrome-headless-shell");
  if (existsSync(cache)) {
    const versions = readdirSync(cache)
      .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }))
      .reverse();
    for (const v of versions) {
      for (const sub of ["chrome-headless-shell-mac-arm64", "chrome-headless-shell-mac-x64", "chrome-headless-shell-linux64"]) {
        const exe = join(cache, v, sub, "chrome-headless-shell");
        if (existsSync(exe)) return exe;
      }
    }
  }
  for (const app of ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium"]) {
    if (existsSync(app)) return app;
  }
  return undefined;
}

export function writePng(svgPath, pngPath, width, height) {
  const browser = findBrowser();
  if (!browser) throw new Error("no headless browser found; run `npx @puppeteer/browsers install chrome-headless-shell@stable` or set PUPPETEER_EXECUTABLE_PATH");
  execFileSync(
    browser,
    ["--headless", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=2", "--default-background-color=FFFFFFFF", `--window-size=${width},${height}`, `--screenshot=${pngPath}`, pathToFileURL(svgPath).href],
    { stdio: ["ignore", "pipe", "pipe"] },
  );
}

// ---------- CLI ----------
async function main(argv) {
  const opt = (flag) => {
    const i = argv.indexOf(flag);
    return i >= 0 ? argv[i + 1] : undefined;
  };
  const layoutPath = argv.find((a, i) => !a.startsWith("--") && !["--out", "--name", "--logos", "--page", "--forbid"].includes(argv[i - 1]));
  if (!layoutPath) {
    console.error("usage: node render.mjs <layout.mjs> [--out dir] [--name base] [--logos dir] [--no-png] [--page out.html] [--check] [--forbid file]");
    process.exit(2);
  }
  const abs = resolve(layoutPath);
  const mod = await import(pathToFileURL(abs).href);
  const layoutDir = dirname(abs);
  const outDir = resolve(opt("--out") ?? layoutDir);
  const name = opt("--name") ?? basename(abs).replace(/\.layout\.m?js$|\.m?js$/, "");
  const forbidFile = opt("--forbid");
  const forbid = forbidFile ? readFileSync(forbidFile, "utf8").split("\n").map((s) => s.trim()).filter((s) => s && !s.startsWith("#")) : [];
  const logoDirs = opt("--logos") ? [resolve(opt("--logos"))] : [];
  const { svg, width, height, failed } = renderLayout(mod.default, { layoutDir, logoDirs, forbid });
  if (failed.length) {
    console.error(formatProblems(failed));
    process.exit(1);
  }
  const svgPath = join(outDir, `${name}.svg`);
  if (argv.includes("--check")) {
    const committed = existsSync(svgPath) ? readFileSync(svgPath, "utf8") : "";
    if (committed !== svg) {
      console.error(`${svgPath} differs from the render of ${layoutPath}; run the render and commit both files`);
      process.exit(1);
    }
    console.log(`ok: ${svgPath} matches its layout`);
    return;
  }
  mkdirSync(outDir, { recursive: true });
  writeFileSync(svgPath, svg);
  console.log(`Wrote ${svgPath} (${width} x ${height})`);
  if (!argv.includes("--no-png")) {
    const pngPath = join(outDir, `${name}.png`);
    writePng(svgPath, pngPath, width, height);
    console.log(`Wrote ${pngPath} (2x)`);
  }
  const page = opt("--page");
  if (page) {
    if (!mod.page) throw new Error("--page needs the layout module to export `page` (see page.mjs)");
    const { buildPage } = await import(pathToFileURL(join(here, "page.mjs")).href);
    writeFileSync(resolve(page), buildPage({ ...mod.page, svg }));
    console.log(`Wrote ${resolve(page)}`);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main(process.argv.slice(2)).catch((err) => {
    console.error(err.message);
    process.exit(1);
  });
}
