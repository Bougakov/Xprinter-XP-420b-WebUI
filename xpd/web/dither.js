// Browser-side image preparation: rotate, crop, scale to the print width, adjust, dither to 1 bit.
// The result is uploaded as a black-and-white PNG at exact print size; the server takes it 1:1.
// (The width follows the loaded media.)
"use strict";

const Dither = (() => {
  const WIDTH = 608;       // default print area (80 mm roll); opts.width overrides
  const MAX_HEIGHT = 6000; // 75 cm of paper; opts.maxHeight (one label) overrides
  const VIEW_MAX = 2048;   // working copy: plenty for 864 dots, light enough to re-dither live

  // The photo turned by `deg` (0/90/180/270) and scaled so its long side is <= VIEW_MAX.
  function makeView(img, deg) {
    const iw = img.naturalWidth || img.width, ih = img.naturalHeight || img.height;
    const k = Math.min(1, VIEW_MAX / Math.max(iw, ih));
    const w = Math.round(iw * k), h = Math.round(ih * k);
    const swap = deg % 180 !== 0;
    const c = document.createElement("canvas");
    c.width = swap ? h : w;
    c.height = swap ? w : h;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.imageSmoothingQuality = "high";
    ctx.translate(c.width / 2, c.height / 2);
    ctx.rotate(deg * Math.PI / 180);
    ctx.drawImage(img, -w / 2, -h / 2, w, h);
    return c;
  }

  // view: canvas from makeView; crop: {x, y, w, h} as fractions of the view.
  // -> canvas (opts.width wide, or narrower to keep within opts.maxHeight), pure black/white
  function render(view, crop, opts, out) {
    const sx = crop.x * view.width, sy = crop.y * view.height;
    const sw = Math.max(1, crop.w * view.width), sh = Math.max(1, crop.h * view.height);
    const turn = opts.strip && sw > sh;  // landscape: run it along the paper
    const maxH = opts.maxHeight || MAX_HEIGHT;
    let w = opts.width || WIDTH;
    const ratio = (turn ? sw : sh) / (turn ? sh : sw);   // height / width as printed
    let h = Math.max(1, Math.round(ratio * w));
    if (h > maxH) { w = Math.max(1, Math.round(maxH / ratio)); h = maxH; }

    const c = out || document.createElement("canvas");
    c.width = w; c.height = h;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, w, h);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.save();
    ctx.translate(w / 2, h / 2);
    if (turn) ctx.rotate(Math.PI / 2);
    const dw = turn ? h : w, dh = turn ? w : h;
    ctx.drawImage(view, sx, sy, sw, sh, -dw / 2, -dh / 2, dw, dh);
    ctx.restore();

    const data = ctx.getImageData(0, 0, w, h);
    const px = data.data;
    const n = w * h;
    const g = new Float32Array(n);
    const b = (opts.brightness || 0) * 1.28;
    const cc = (opts.contrast || 0) * 2.55;
    const f = (259 * (cc + 255)) / (255 * (259 - cc));
    for (let i = 0, p = 0; i < n; i++, p += 4) {
      const lum = 0.299 * px[p] + 0.587 * px[p + 1] + 0.114 * px[p + 2];
      g[i] = f * (lum - 128) + 128 + b;
    }
    diffuse(g, w, h, opts.algo || "fs");
    for (let i = 0, p = 0; i < n; i++, p += 4) {
      const v = g[i] < 128 ? 0 : 255;
      px[p] = px[p + 1] = px[p + 2] = v;
      px[p + 3] = 255;
    }
    ctx.putImageData(data, 0, 0);
    return c;
  }

  // in place: g becomes 0 / 255
  function diffuse(g, w, h, algo) {
    if (algo === "threshold") {
      for (let i = 0; i < g.length; i++) g[i] = g[i] < 128 ? 0 : 255;
      return;
    }
    const atk = algo === "atkinson";
    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const i = y * w + x;
        const old = g[i];
        const v = old < 128 ? 0 : 255;
        g[i] = v;
        const e = old - v;
        if (atk) {
          const e8 = e / 8;
          if (x + 1 < w) g[i + 1] += e8;
          if (x + 2 < w) g[i + 2] += e8;
          if (y + 1 < h) {
            if (x > 0) g[i + w - 1] += e8;
            g[i + w] += e8;
            if (x + 1 < w) g[i + w + 1] += e8;
          }
          if (y + 2 < h) g[i + 2 * w] += e8;
        } else {
          if (x + 1 < w) g[i + 1] += e * 7 / 16;
          if (y + 1 < h) {
            if (x > 0) g[i + w - 1] += e * 3 / 16;
            g[i + w] += e * 5 / 16;
            if (x + 1 < w) g[i + w + 1] += e / 16;
          }
        }
      }
    }
  }

  function toBlob(canvas) {
    return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  }

  return { makeView, render, toBlob, WIDTH };
})();
