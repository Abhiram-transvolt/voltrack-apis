/**
 * Transvolt chart watermark + traceability QR — single source of truth.
 *
 * Previously each template carried its own copy of createWatermarkPlugin().
 * The copies drifted, so the same bug had to be fixed in five places and most
 * charts had no watermark at all. Everything now routes through this file:
 *
 *   - Registered globally, so EVERY Chart.js chart on every page gets the
 *     watermark and QR with no per-page wiring.
 *   - The scroll container is auto-detected, so on horizontally scrollable
 *     charts the watermark and QR stay pinned to the visible slice while the
 *     content slides underneath — identical behaviour everywhere.
 *   - Templates that still call createWatermarkPlugin({...}) keep working;
 *     that name now delegates here, so their config still applies.
 *
 * Load this in <head>, BEFORE Chart.js. It intercepts the assignment of
 * window.Chart so the global plugin is registered before any page code can
 * construct a chart.
 */
(function (global) {
    'use strict';

    var QR_LIB_SRC = 'https://cdn.jsdelivr.net/npm/qrcode/build/qrcode.min.js';

    var DEFAULTS = {
        text: 'TRANSVOLT',
        alpha: 0.08,
        scale: 0.30,
        minFontSize: 22,
        maxFontSize: 72,
        color: '#000',
        fontWeight: 'bold',
        fontFamily: 'sans-serif',
        showQr: true,
        // Sized so the QR is actually scannable off a screen. A ~25-module QR
        // needs >=2px per module to decode reliably; the old 34px floor gave
        // ~1.2px, so the badge could never be read - defeating its purpose.
        // Trimmed down from 60/96/10 — still safely above the ~50px/2px-per-
        // module floor, just smaller and with less reserved headroom above
        // the chart than before.
        qrScale: 0.09,
        qrMinSize: 52,
        qrMaxSize: 78,
        qrPadding: 6,
        qrBgAlpha: 0.9,
        // 'top-right' (default) | 'bottom-right' | 'top-left' | 'bottom-left'
        qrPosition: 'top-right',
        // Horizontal scroll container. Left null it is auto-detected by walking
        // up from the canvas; set it explicitly to override.
        viewportEl: null,
        id: 'transvolt-watermark'
    };

    // ── QR generation ────────────────────────────────────────────────────────
    // One canvas per payload, shared by every chart on the page.
    var qrCache = {};
    var qrLibLoading = null;

    function identity() {
        var u = global.CHART_QR_USER || {};
        return {
            name: u.name || 'user',
            email: u.email || ''
        };
    }

    // Keep the encoded text short: fewer characters means a lower QR version
    // (fewer modules), so each module gets more pixels at the same badge size
    // and the code stays scannable.
    function identityPayload() {
        var id = identity();
        var name = (id.name || '').trim();
        var email = (id.email || '').trim();
        if (!email) return name || 'user';
        // Most accounts use the email as the username; don't encode it twice.
        if (name.toLowerCase() === email.toLowerCase()) return email;
        return name + ' <' + email + '>';
    }


    function loadQrLib() {
        if (global.QRCode && typeof global.QRCode.toCanvas === 'function') {
            return Promise.resolve(true);
        }
        if (qrLibLoading) return qrLibLoading;
        qrLibLoading = new Promise(function (resolve) {
            // Some pages already include the library; only inject if missing.
            var existing = document.querySelector('script[data-transvolt-qr]');
            if (!existing) {
                var el = document.createElement('script');
                el.src = QR_LIB_SRC;
                el.async = true;
                el.setAttribute('data-transvolt-qr', '1');
                el.onerror = function () { resolve(false); };
                document.head.appendChild(el);
            }
            var waited = 0;
            var tick = setInterval(function () {
                if (global.QRCode && typeof global.QRCode.toCanvas === 'function') {
                    clearInterval(tick);
                    resolve(true);
                } else if ((waited += 100) > 8000) {
                    clearInterval(tick);
                    resolve(false);
                }
            }, 100);
        });
        return qrLibLoading;
    }

    function getQrCanvas(payload) {
        if (qrCache[payload] !== undefined) return Promise.resolve(qrCache[payload]);
        qrCache[payload] = null; // in-flight marker; avoids duplicate work
        return loadQrLib().then(function (ok) {
            if (!ok) return null;
            return new Promise(function (resolve) {
                var el = document.createElement('canvas');
                global.QRCode.toCanvas(el, payload, {
                    errorCorrectionLevel: 'M',
                    margin: 1,
                    width: 256,
                    color: { dark: '#000000', light: '#FFFFFF' }
                }, function (err) {
                    if (err) { resolve(null); return; }
                    qrCache[payload] = el;
                    resolve(el);
                });
            });
        });
    }

    // ── Scroll container detection ───────────────────────────────────────────
    // Nearest ancestor that actually scrolls horizontally. Detecting this
    // removes the need for every page to wire up a viewportEl by hand, which
    // is what made behaviour inconsistent between pages.
    function findScrollParent(el) {
        var node = el && el.parentElement;
        while (node && node !== document.body) {
            var style;
            try { style = global.getComputedStyle(node); } catch (e) { return null; }
            var ox = style.overflowX;
            if ((ox === 'auto' || ox === 'scroll') && node.scrollWidth > node.clientWidth + 1) {
                return node;
            }
            node = node.parentElement;
        }
        return null;
    }

    // ── Visible band ─────────────────────────────────────────────────────────
    // Measured from live rects. Deriving it from scrollLeft double-counts the
    // y-axis gutter and pushes the QR off past the right edge.
    function visibleBand(chart, ca, viewportEl) {
        var band = { left: ca.left, right: ca.right };
        if (!viewportEl || !chart.canvas) return band;
        var vp = viewportEl.getBoundingClientRect();
        var cv = chart.canvas.getBoundingClientRect();
        if (!cv.width) return band;
        var ratio = chart.width / cv.width;
        var l = Math.max(ca.left, (vp.left - cv.left) * ratio);
        var r = Math.min(ca.right, (vp.right - cv.left) * ratio);
        if (r > l) { band.left = l; band.right = r; }
        return band;
    }

    // Sized from the canvas, not the plot area: the plot area shrinks once the
    // headroom below is reserved, and a size that fed back into its own reserve
    // would oscillate between renders.
    function qrSizeFor(chart, wm) {
        var minDim = Math.min(chart.width || 0, chart.height || 0);
        return Math.max(wm.qrMinSize, Math.min(wm.qrMaxSize, minDim * wm.qrScale));
    }

    // Reserve a strip above the plot for a top-positioned QR, so the badge sits
    // clear of the data instead of on top of it. Chart.js applies layout padding
    // before computing chartArea, which is what gives us the gap to draw into.
    function reserveHeadroom(chart, wm) {
        if (!wm.showQr) return;
        var pos = wm.qrPosition || 'top-right';
        if (pos.indexOf('top-') !== 0) return;
        var opts = chart.options || (chart.options = {});
        var layout = opts.layout || (opts.layout = {});
        var pad = layout.padding;
        var need = qrSizeFor(chart, wm) + wm.qrPadding * 2;

        if (pad == null || typeof pad === 'number') {
            var base = (typeof pad === 'number') ? pad : 0;
            layout.padding = { top: Math.max(base, need), right: base, bottom: base, left: base };
        } else {
            pad.top = Math.max(pad.top || 0, need);
        }
    }

    function draw(chart, wm) {
        var ca = chart.chartArea;
        if (!ca) return;
        var ctx = chart.ctx;

        var viewportEl = wm.viewportEl;
        if (viewportEl === null || viewportEl === undefined) {
            // Cache per chart: the DOM walk is not free and runs every frame.
            if (chart.$tvScrollParent === undefined) {
                chart.$tvScrollParent = findScrollParent(chart.canvas);
            }
            viewportEl = chart.$tvScrollParent;
        }

        var band = visibleBand(chart, ca, viewportEl);
        var minDim = Math.min(ca.right - ca.left, ca.bottom - ca.top);
        var fontSize = Math.max(wm.minFontSize, Math.min(wm.maxFontSize, minDim * wm.scale));

        ctx.save();
        ctx.globalAlpha = wm.alpha;
        ctx.font = wm.fontWeight + ' ' + fontSize + 'px ' + wm.fontFamily;
        ctx.fillStyle = wm.color;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(wm.text, band.left + (band.right - band.left) / 2,
                     ca.top + (ca.bottom - ca.top) / 2);
        ctx.restore();

        if (!wm.showQr) return;
        var payload = identityPayload();
        var qr = qrCache[payload];
        if (qr === undefined) {
            // Kick off generation; a later frame will draw it.
            getQrCanvas(payload).then(function () { try { chart.draw(); } catch (e) {} });
            return;
        }
        if (!qr) return;

        var size = qrSizeFor(chart, wm);
        var pos = wm.qrPosition || 'top-right';
        var x = pos.indexOf('-left') > -1
            ? Math.max(ca.left, band.left + wm.qrPadding)
            : Math.max(ca.left, band.right - size - wm.qrPadding);

        var y;
        if (pos.indexOf('top-') === 0) {
            // Prefer the headroom reserved in beforeLayout: sitting above the
            // plot means the badge can never cover a bar or a line. Only fall
            // back to overlaying the plot if that space isn't there.
            var above = ca.top - size - wm.qrPadding;
            y = (above >= 2) ? above : ca.top + wm.qrPadding;
        } else {
            y = ca.bottom - size - wm.qrPadding;
        }

        ctx.save();
        ctx.globalAlpha = wm.qrBgAlpha;
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(x - 4, y - 4, size + 8, size + 8);
        ctx.strokeStyle = '#333333';
        ctx.lineWidth = 1;
        ctx.strokeRect(x - 4, y - 4, size + 8, size + 8);
        ctx.restore();

        ctx.save();
        ctx.globalAlpha = 1.0;
        try { ctx.drawImage(qr, x, y, size, size); } catch (e) { /* no-op */ }
        ctx.restore();
    }

    // Repaint on scroll: Chart.js only redraws on data/resize, so without this
    // the watermark and QR lag at their previous offsets while scrolling.
    function bindViewportRedraw(chart, viewportEl) {
        if (!chart || !viewportEl || viewportEl.$tvBound) return;
        viewportEl.$tvBound = true;
        viewportEl.addEventListener('scroll', function () {
            try { chart.draw(); } catch (e) { /* chart destroyed */ }
        }, { passive: true });
    }

    function merge(config) {
        var wm = {};
        for (var k in DEFAULTS) if (DEFAULTS.hasOwnProperty(k)) wm[k] = DEFAULTS[k];
        if (config) for (var c in config) if (config.hasOwnProperty(c)) wm[c] = config[c];
        return wm;
    }

    /** Per-chart plugin — kept for templates that pass their own config. */
    function createPlugin(config) {
        var wm = merge(config);
        return {
            id: wm.id,
            // Marks this as one of ours so the global plugin stands down for
            // this chart. Checked via the chart's plugin list rather than a
            // flag set at draw time: Chart.js runs registered plugins before
            // per-chart ones, so a draw-time flag would always be set too late
            // and both would paint.
            $tvLocal: true,
            beforeLayout: function (chart) { reserveHeadroom(chart, wm); },
            afterDraw: function (chart) {
                var el = wm.viewportEl;
                if (el === null || el === undefined) {
                    if (chart.$tvScrollParent === undefined) {
                        chart.$tvScrollParent = findScrollParent(chart.canvas);
                    }
                    el = chart.$tvScrollParent;
                }
                bindViewportRedraw(chart, el);
                draw(chart, wm);
            }
        };
    }

    function hasLocalWatermark(chart) {
        if (chart.$tvHasLocal !== undefined) return chart.$tvHasLocal;
        var list = (chart.config && chart.config.plugins) || [];
        var found = false;
        for (var i = 0; i < list.length; i++) {
            if (list[i] && list[i].$tvLocal) { found = true; break; }
        }
        chart.$tvHasLocal = found;
        return found;
    }

    /** Global plugin — covers every chart that did not opt in explicitly. */
    var globalPlugin = {
        id: 'transvolt-global-watermark',
        beforeLayout: function (chart) {
            if (hasLocalWatermark(chart)) return;
            reserveHeadroom(chart, merge(null));
        },
        afterDraw: function (chart) {
            // This chart passed its own watermark plugin; don't double up.
            if (hasLocalWatermark(chart)) return;
            var el = chart.$tvScrollParent;
            if (el === undefined) {
                el = chart.$tvScrollParent = findScrollParent(chart.canvas);
            }
            bindViewportRedraw(chart, el);
            draw(chart, merge(null));
        }
    };

    function register(ChartLib) {
        if (!ChartLib || typeof ChartLib.register !== 'function') return false;
        if (ChartLib.$tvRegistered) return true;
        try {
            ChartLib.register(globalPlugin);
            ChartLib.$tvRegistered = true;
            return true;
        } catch (e) {
            return false;
        }
    }

    // Chart.js is loaded per-page from a CDN, after this file. Intercept the
    // assignment so the global plugin is registered before any page code runs.
    if (global.Chart) {
        register(global.Chart);
    } else {
        var held;
        try {
            Object.defineProperty(global, 'Chart', {
                configurable: true,
                enumerable: true,
                get: function () { return held; },
                set: function (v) { held = v; register(v); }
            });
        } catch (e) {
            // Property not redefinable — fall back to polling.
            var waited = 0;
            var tick = setInterval(function () {
                if (global.Chart && register(global.Chart)) clearInterval(tick);
                else if ((waited += 100) > 15000) clearInterval(tick);
            }, 100);
        }
    }

    global.TransvoltWatermark = {
        createPlugin: createPlugin,
        bindViewportRedraw: bindViewportRedraw,
        findScrollParent: findScrollParent,
        defaults: DEFAULTS
    };

    // Templates call these as bare globals.
    if (!global.createWatermarkPlugin) global.createWatermarkPlugin = createPlugin;
    if (!global.bindViewportRedraw) global.bindViewportRedraw = bindViewportRedraw;

})(window);
