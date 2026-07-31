/**
 * Global right-click context menu for vehicle registration numbers.
 *
 * Mark any element that displays a vehicle registration number with
 * data-vehicle-number="REG123" (works on server-rendered elements and on
 * elements built dynamically in JS). Right-clicking it opens a menu of
 * per-vehicle pages, each launching in a new tab pre-filtered to that
 * vehicle — no page navigation, no lost context on the current page.
 *
 * The page list comes from window.VEHICLE_CONTEXT_MENU_PAGES, an array of
 * { group, label, url } where url contains the literal token __REG__ in
 * place of the registration number. See
 * dashboard/templates/dashboard/partials/_vehicle_context_menu.html for how
 * that config is generated (with {% url %}) and included.
 *
 * Depot awareness: the full menu (Vehicle Detail, Live Tracker, Tear Sheet,
 * DTC/Alerts, reports, ...) shows for every vehicle on every depot — only the
 * "Live Tracker" entry's destination changes. That one entry carries
 * { ultratechUrl, globalUrl } instead of a plain url: IPLT/Ultratech has its
 * own vehicle-wise Live Tracker page (ultratechUrl); every other depot has no
 * such page, so it opens the Global Tracker instead (globalUrl, with
 * __PROJECT_SLUG__ filled in).
 *
 * An element can pin its own depot with data-vehicle-project="<SPV code>"
 * (e.g. "UMT", "MBMT", "nagpur", "GTI", ...) — needed on pages like Global
 * Tracker's own vehicle list/map, which can show several depots' vehicles
 * side by side via its in-page project switcher. Every other element (i.e.
 * almost everything — a page's vehicles all belong to whichever single
 * project that page itself is scoped to) has no such attribute, so this menu
 * falls back to window.VEHICLE_CONTEXT_MENU_DEFAULT_IS_ULTRATECH /
 * _PROJECT_SLUG, server-rendered per page from the exact same project
 * context (show_iplt_links / selected_project_slug) the sidebar's own
 * IPLT-vs-Global-Tracker nav link split uses.
 */
(function () {
    var STYLE_ID = 'vcm-styles';
    var menuEl = null;

    function injectStyles() {
        if (document.getElementById(STYLE_ID)) return;
        var style = document.createElement('style');
        style.id = STYLE_ID;
        style.textContent = [
            '.vcm-menu{position:fixed;z-index:9999;min-width:230px;max-width:290px;',
            'background:#fff;border:1px solid #e5e7eb;border-radius:10px;',
            'box-shadow:0 10px 30px rgba(0,0,0,.15),0 2px 8px rgba(0,0,0,.08);',
            'padding:6px;font-size:13px;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;',
            'max-height:80vh;overflow-y:auto;animation:vcm-pop .12s ease-out;}',
            '@keyframes vcm-pop{from{opacity:0;transform:scale(.97)}to{opacity:1;transform:scale(1)}}',
            '.vcm-menu-header{padding:6px 10px 8px;font-weight:700;font-size:12px;color:#1d4ed8;',
            'border-bottom:1px solid #f1f5f9;margin-bottom:4px;',
            'font-family:ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.02em;',
            'white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}',
            '.vcm-menu-group{padding:8px 10px 2px;font-size:10px;font-weight:700;text-transform:uppercase;',
            'letter-spacing:.06em;color:#9ca3af;}',
            '.vcm-menu-item{display:flex;align-items:center;justify-content:space-between;gap:8px;',
            'width:100%;text-align:left;padding:7px 10px;border:none;background:transparent;',
            'border-radius:6px;color:#374151;cursor:pointer;transition:background-color .1s,color .1s;',
            'font-size:13px;font-family:inherit;}',
            '.vcm-menu-item:hover,.vcm-menu-item:focus-visible{background:#eff6ff;color:#1d4ed8;outline:none;}',
            '.vcm-item-icon{opacity:.4;font-size:11px;flex-shrink:0;}',
            '.vcm-menu-item:hover .vcm-item-icon{opacity:.7;}',
            'body.theme-dark .vcm-menu{background:#1e293b;border-color:#334155;',
            'box-shadow:0 10px 30px rgba(0,0,0,.45);}',
            'body.theme-dark .vcm-menu-header{color:#60a5fa;border-bottom-color:#334155;}',
            'body.theme-dark .vcm-menu-group{color:#64748b;}',
            'body.theme-dark .vcm-menu-item{color:#cbd5e1;}',
            'body.theme-dark .vcm-menu-item:hover,body.theme-dark .vcm-menu-item:focus-visible{',
            'background:#334155;color:#93c5fd;}',
            /* Hint that a vehicle number is right-clickable, everywhere it appears */
            '[data-vehicle-number]{cursor:context-menu;transition:color .12s ease;}',
            '[data-vehicle-number]:hover{color:#2563eb !important;}',
            'body.theme-dark [data-vehicle-number]:hover{color:#60a5fa !important;}'
        ].join('');
        document.head.appendChild(style);
    }

    function closeMenu() {
        if (menuEl) {
            menuEl.remove();
            menuEl = null;
        }
        document.removeEventListener('click', closeMenu);
        document.removeEventListener('contextmenu', closeOnOtherContextMenu, true);
        document.removeEventListener('scroll', closeMenu, true);
        document.removeEventListener('keydown', onKeydown);
    }

    function onKeydown(e) {
        if (e.key === 'Escape') closeMenu();
    }

    function closeOnOtherContextMenu(e) {
        // Let the main contextmenu handler decide whether to reopen on a new target
        if (!menuEl || !menuEl.contains(e.target)) closeMenu();
    }

    function pathOf(url) {
        try {
            return new URL(url, window.location.origin).pathname;
        } catch (e) {
            return url.split('?')[0];
        }
    }

    var ULTRATECH_ALIASES = ['', 'ULTRATECH', 'IPLT'];

    // Matches dashboard.project_routing.project_to_slug: lowercase, "_" -> "-".
    function projectSlug(project) {
        return String(project || '').toLowerCase().replace(/_/g, '-');
    }

    function buildMenu(reg, project, x, y) {
        closeMenu();

        var isUltratech, slug;
        if (project) {
            isUltratech = ULTRATECH_ALIASES.indexOf(project.toUpperCase()) !== -1;
            slug = projectSlug(project);
        } else {
            // No per-element depot: use this page's own project context.
            isUltratech = typeof window.VEHICLE_CONTEXT_MENU_DEFAULT_IS_ULTRATECH === 'boolean'
                ? window.VEHICLE_CONTEXT_MENU_DEFAULT_IS_ULTRATECH
                : true;
            slug = window.VEHICLE_CONTEXT_MENU_DEFAULT_PROJECT_SLUG || '';
        }

        // Every entry shows regardless of depot; only ones with
        // ultratechUrl/globalUrl (currently just "Live Tracker") pick their
        // destination based on the resolved depot above.
        var allPages = (window.VEHICLE_CONTEXT_MENU_PAGES || []).map(function (page) {
            if (!page.ultratechUrl && !page.globalUrl) return page;
            var url = isUltratech
                ? page.ultratechUrl
                : (page.globalUrl || '').replace('__PROJECT_SLUG__', slug);
            return Object.assign({}, page, { url: url });
        });
        if (!allPages.length) return;

        // Hide whichever entry points at the page currently open — no point
        // offering to "jump" to where you already are.
        var currentPath = window.location.pathname.toLowerCase();
        var pages = allPages.filter(function (page) {
            var candidateUrl = page.url.replace('__REG__', encodeURIComponent(reg));
            return pathOf(candidateUrl).toLowerCase() !== currentPath;
        });
        if (!pages.length) return;

        menuEl = document.createElement('div');
        menuEl.className = 'vcm-menu';
        menuEl.setAttribute('role', 'menu');

        var header = document.createElement('div');
        header.className = 'vcm-menu-header';
        header.textContent = reg;
        menuEl.appendChild(header);

        var lastGroup = null;
        pages.forEach(function (page) {
            if (page.group && page.group !== lastGroup) {
                var groupEl = document.createElement('div');
                groupEl.className = 'vcm-menu-group';
                groupEl.textContent = page.group;
                menuEl.appendChild(groupEl);
                lastGroup = page.group;
            }
            var item = document.createElement('button');
            item.type = 'button';
            item.className = 'vcm-menu-item';
            item.setAttribute('role', 'menuitem');

            var label = document.createElement('span');
            label.textContent = page.label;
            var icon = document.createElement('span');
            icon.className = 'vcm-item-icon';
            icon.textContent = '↗';
            item.appendChild(label);
            item.appendChild(icon);

            item.addEventListener('click', function () {
                var url = page.url.replace('__REG__', encodeURIComponent(reg));
                window.open(url, '_blank', 'noopener');
                closeMenu();
            });
            menuEl.appendChild(item);
        });

        document.body.appendChild(menuEl);

        var rect = menuEl.getBoundingClientRect();
        var left = x;
        var top = y;
        if (left + rect.width > window.innerWidth) left = window.innerWidth - rect.width - 8;
        if (top + rect.height > window.innerHeight) top = window.innerHeight - rect.height - 8;
        menuEl.style.left = Math.max(8, left) + 'px';
        menuEl.style.top = Math.max(8, top) + 'px';

        // Deferred so the click/contextmenu that opened the menu doesn't immediately close it
        setTimeout(function () {
            document.addEventListener('click', closeMenu);
            document.addEventListener('contextmenu', closeOnOtherContextMenu, true);
            document.addEventListener('scroll', closeMenu, true);
            document.addEventListener('keydown', onKeydown);
        }, 0);
    }

    document.addEventListener('contextmenu', function (e) {
        var target = e.target.closest('[data-vehicle-number]');
        if (!target) return;
        var reg = (target.getAttribute('data-vehicle-number') || '').trim();
        if (!reg) return;
        var project = (target.getAttribute('data-vehicle-project') || '').trim();
        e.preventDefault();
        buildMenu(reg, project, e.clientX, e.clientY);
    });

    // Inject the hover-highlight styles immediately so vehicle numbers read as
    // interactive even before the first right-click.
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', injectStyles);
    } else {
        injectStyles();
    }
})();
