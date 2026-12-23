// When a background request finds the session ended, say so and offer to sign in, instead of letting each
// page show its own "Something went wrong". Server side: dashboard/session_expiry.py.
(function () {
    'use strict';
    if (window.__sessionGuard) return;
    window.__sessionGuard = true;

    var shown = false;

    function loginUrl(base) {
        var here = location.pathname + location.search;
        return (base || '/login/') + '?next=' + encodeURIComponent(here);
    }

    function panel(title, text, button, onClick, autoSeconds) {
        if (shown) return;
        shown = true;
        var wrap = document.createElement('div');
        wrap.setAttribute('role', 'alertdialog');
        wrap.setAttribute('aria-modal', 'true');
        wrap.style.cssText = 'position:fixed;inset:0;z-index:2147483000;display:flex;align-items:center;' +
            'justify-content:center;background:rgba(15,23,42,.55);font-family:inherit;';
        var box = document.createElement('div');
        box.style.cssText = 'background:#fff;border-radius:12px;max-width:380px;width:calc(100% - 32px);' +
            'padding:24px;text-align:center;box-shadow:0 20px 40px rgba(0,0,0,.25);';
        var h = document.createElement('p');
        h.style.cssText = 'font-size:16px;font-weight:600;color:#111827;margin:0 0 8px;';
        h.textContent = title;
        var p = document.createElement('p');
        p.style.cssText = 'font-size:14px;color:#4b5563;margin:0 0 18px;';
        p.textContent = text;
        var b = document.createElement('button');
        b.type = 'button';
        b.textContent = button;
        b.style.cssText = 'background:#4f46e5;color:#fff;border:0;border-radius:8px;padding:9px 18px;' +
            'font-size:14px;font-weight:600;cursor:pointer;';
        b.addEventListener('click', onClick);
        box.appendChild(h); box.appendChild(p); box.appendChild(b);
        if (autoSeconds) {
            var note = document.createElement('p');
            note.style.cssText = 'font-size:12px;color:#9ca3af;margin:12px 0 0;';
            box.appendChild(note);
            var left = autoSeconds;
            var tick = function () {
                note.textContent = 'Taking you there in ' + left + ' s';
                if (left-- <= 0) { onClick(); return; }
                setTimeout(tick, 1000);
            };
            tick();
        }
        wrap.appendChild(box);
        document.body.appendChild(wrap);
        b.focus();
    }

    function sessionEnded(message, base) {
        panel('Session ended', message || 'Your session has expired. Please sign in again.', 'Sign in again',
            function () { location.href = loginUrl(base); }, 8);
    }

    function stalePage(message) {
        panel('Page out of date', message || 'This page is out of date. Please reload it and try again.', 'Reload page',
            function () { location.reload(); });
    }

    function inspect(response) {
        try {
            var url = new URL(response.url, location.href);
            if (response.redirected && url.pathname.replace(/\/$/, '') === '/login' &&
                location.pathname.replace(/\/$/, '') !== '/login') {
                sessionEnded();
                return;
            }
            if (response.status !== 401 && response.status !== 403) return;
            response.clone().json().then(function (body) {
                if (body && body.session_expired) sessionEnded(body.error, body.login_url);
                else if (body && body.stale_page) stalePage(body.error);
            }).catch(function () { /* not JSON: leave it to the page */ });
        } catch (e) { /* never get in the way of the request */ }
    }

    var original = window.fetch;
    if (original) {
        window.fetch = function () {
            return original.apply(this, arguments).then(function (response) {
                inspect(response);
                return response;
            });
        };
    }

    // jQuery ajax, for the pages that still use it.
    document.addEventListener('DOMContentLoaded', function () {
        if (!window.jQuery) return;
        window.jQuery(document).ajaxComplete(function (_event, xhr) {
            var body = xhr && xhr.responseJSON;
            if (xhr && xhr.status === 401 && body && body.session_expired) sessionEnded(body.error, body.login_url);
            else if (xhr && xhr.status === 403 && body && body.stale_page) stalePage(body.error);
        });
    });
})();
