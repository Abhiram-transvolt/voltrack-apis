/**
 * Vehicle Number Suggestor - Simple utility for registration number autocomplete
 * 
 * Usage:
 * 1. Add data-vehicle-suggester to any input field for registration numbers
 * 2. Optionally add data-project attribute to specify project (uses active project if not specified)
 * 3. Initialize with: new VehicleSuggester()
 * 
 * Example HTML:
 * <input type="text" id="vehicle-reg" data-vehicle-suggester placeholder="Enter vehicle number">
 * 
 * Or with project:
 * <input type="text" data-vehicle-suggester data-project="MBMT" placeholder="Enter vehicle number">
 */

class VehicleSuggester {
    constructor(options = {}) {
        const basePath = this.getApiBasePath();
        this.options = {
            apiEndpoint: `${basePath}api/vehicle-suggestions/`,
            validationEndpoint: `${basePath}api/validate-vehicle-number/`,
            vehicleInfoEndpoint: `${basePath}api/vehicle-info/`,
            otherProjectsEndpoint: `${basePath}api/vehicle-other-projects/`,
            otherProjectsMinChars: 6,
            otherProjectsCacheMs: 60000,
            minChars: 1,
            debounceMs: 150,
            maxSuggestions: 10,
            dropdownClass: 'vehicle-suggester-dropdown',
            highlightClass: 'vehicle-suggester-highlight',
            ...options
        };
        
        this.debounceTimers = new Map();
        this.autofillTimers = new Map();
        this.activeSuggesters = [];
        
        this.init();
    }

    getApiBasePath() {
        const path = window.location.pathname || '/';
        const match = path.match(/^(.*?)(?:\/(vehicle|battery|reports|alarms|roster|globaltracker|livetracker|livenotif|mis|dashboard)\/.*)$/);
        if (match) {
            const base = match[1] || '';
            return base.endsWith('/') ? base : `${base}/`;
        }

        return '/';
    }

    isDarkTheme() {
        return document.body && document.body.classList.contains('theme-dark');
    }

    getThemeColors() {
        if (this.isDarkTheme()) {
            return {
                dropdownBg: '#0f172a',
                dropdownBorder: '#334155',
                itemText: '#e2e8f0',
                itemBorder: '#1e293b',
                itemHoverBg: '#1e293b',
                activeBg: '#1d4ed8',
                highlight: '#93c5fd'
            };
        }

        return {
            dropdownBg: '#ffffff',
            dropdownBorder: '#dddddd',
            itemText: '#111827',
            itemBorder: '#f0f0f0',
            itemHoverBg: '#f5f5f5',
            activeBg: '#dbeafe',
            highlight: '#2563eb'
        };
    }
    
    init() {
        this.ensureScrollbarStyles();

        // Find all inputs with data-vehicle-suggester attribute
        const inputs = document.querySelectorAll('[data-vehicle-suggester]');
        
        inputs.forEach(input => {
            this.attachSuggester(input);
        });
    }

    ensureScrollbarStyles() {
        const styleId = 'vehicle-suggester-scrollbar-styles';
        if (document.getElementById(styleId)) return;

        const style = document.createElement('style');
        style.id = styleId;
        style.textContent = `
            .vehicle-suggester-dropdown {
                scrollbar-width: thin;
                scrollbar-color: #cbd5e1 #f8fafc;
            }

            .vehicle-suggester-dropdown::-webkit-scrollbar {
                width: 8px;
            }

            .vehicle-suggester-dropdown::-webkit-scrollbar-track {
                background: #f8fafc;
                border-radius: 8px;
            }

            .vehicle-suggester-dropdown::-webkit-scrollbar-thumb {
                background: #cbd5e1;
                border-radius: 8px;
            }

            .vehicle-suggester-dropdown::-webkit-scrollbar-thumb:hover {
                background: #94a3b8;
            }

            body.theme-dark .vehicle-suggester-dropdown {
                scrollbar-color: #475569 #0b1220;
            }

            body.theme-dark .vehicle-suggester-dropdown::-webkit-scrollbar-track {
                background: #0b1220;
            }

            body.theme-dark .vehicle-suggester-dropdown::-webkit-scrollbar-thumb {
                background: #475569;
            }

            body.theme-dark .vehicle-suggester-dropdown::-webkit-scrollbar-thumb:hover {
                background: #64748b;
            }
        `;

        document.head.appendChild(style);
    }
    
    attachSuggester(input) {
        // Store suggester instance
        input.suggester = this;

        // Disable browser autofill/history for registration inputs
        input.setAttribute('autocomplete', 'off');
        input.setAttribute('autocorrect', 'off');
        input.setAttribute('autocapitalize', 'none');
        input.setAttribute('spellcheck', 'false');
        input.setAttribute('name', input.getAttribute('name') || `vehicle_reg_${Date.now()}`);

        const parentForm = input.closest('form');
        if (parentForm) {
            parentForm.setAttribute('autocomplete', 'off');
        }
        
        // Create dropdown container
        const dropdown = document.createElement('div');
        dropdown.className = this.options.dropdownClass;
        dropdown.style.display = 'none';
        dropdown.style.position = 'absolute';
        dropdown.style.top = '100%';
        dropdown.style.left = '0';
        dropdown.style.right = '0';
        dropdown.style.maxHeight = '200px';
        dropdown.style.overflowY = 'auto';
        const colors = this.getThemeColors();
        dropdown.style.backgroundColor = colors.dropdownBg;
        dropdown.style.border = `1px solid ${colors.dropdownBorder}`;
        dropdown.style.borderRadius = '4px';
        dropdown.style.zIndex = '1000';
        dropdown.style.marginTop = '2px';
        
        // Position input container as relative
        if (input.parentElement.style.position !== 'relative' && input.parentElement.style.position !== 'absolute') {
            input.parentElement.style.position = 'relative';
        }
        
        input.parentElement.appendChild(dropdown);
        input.dropdown = dropdown;
        
        // Add event listeners
        input.addEventListener('input', (e) => this.handleInput(e));
        input.addEventListener('blur', (e) => this.handleBlur(e));
        input.addEventListener('focus', (e) => this.handleFocus(e));
        input.addEventListener('keydown', (e) => this.handleKeydown(e));
        input.addEventListener('change', (e) => this.handleAutoFill(e));
        input.addEventListener('blur', (e) => this.handleAutoFill(e));

        // Block form submission when a suggester field holds a value that is
        // not a real vehicle. We listen in the CAPTURE phase so this gate runs
        // BEFORE any of the page's own submit handlers (which are registered in
        // the bubble phase). When validation is pending/failed we call
        // stopImmediatePropagation() so those page handlers never run.
        if (parentForm && !parentForm._vsBound) {
            parentForm._vsBound = true;
            parentForm.addEventListener('submit', (ev) => {
                // Re-entry after a successful validation pass — let it through
                // so the page's own submit handlers (spinner, etc.) can run.
                if (parentForm._vsAllowSubmit) {
                    parentForm._vsAllowSubmit = false;
                    return;
                }

                const fields = Array.from(
                    parentForm.querySelectorAll('[data-vehicle-suggester]')
                ).filter(inp => inp.value.trim());

                // Empty fields are allowed (means "all vehicles"); only fields
                // that aren't already confirmed valid need checking.
                const pending = fields.filter(inp => inp._validState !== true);
                if (pending.length === 0) return;

                // Stop the submit AND every other handler on this form.
                ev.preventDefault();
                ev.stopImmediatePropagation();

                // Resolve each field: a full reg is kept, a partial that matches
                // exactly one vehicle is auto-completed to its full number, and
                // anything ambiguous or unknown blocks the submit.
                Promise.all(pending.map(inp => this.resolveField(inp))).then(results => {
                    if (results.every(Boolean)) {
                        parentForm._vsAllowSubmit = true;
                        if (typeof parentForm.requestSubmit === 'function') {
                            parentForm.requestSubmit();
                        } else {
                            parentForm.submit();
                        }
                    } else {
                        const firstBad = pending.find(inp => inp._validState === false);
                        if (firstBad) firstBad.focus();
                    }
                });
            }, true);  // <-- capture phase
        }

        this.activeSuggesters.push(input);
    }
    
    handleInput(e) {
        const input = e.target;

        // Force uppercase — registration numbers are always uppercase
        const pos = input.selectionStart;
        input.value = input.value.toUpperCase();
        try { input.setSelectionRange(pos, pos); } catch (_) {}

        const query = input.value.trim();

        // Reset any error state while the user is editing
        this.setInputValid(input, null);

        // Clear existing debounce timer
        if (this.debounceTimers.has(input)) {
            clearTimeout(this.debounceTimers.get(input));
        }

        if (query.length < this.options.minChars) {
            input.dropdown.style.display = 'none';
            input._suggestions = [];
            return;
        }

        // Debounce API call
        const timer = setTimeout(() => {
            this.fetchSuggestions(input, query);
        }, this.options.debounceMs);

        this.debounceTimers.set(input, timer);

        this.scheduleAutoFill(input, query);
    }

    handleFocus(e) {
        const input = e.target;
        if (input.value.trim().length >= this.options.minChars) {
            input.dropdown.style.display = 'block';
        }
    }

    handleBlur(e) {
        const input = e.target;
        // Delay to allow pointerdown on a suggestion to fire first
        setTimeout(() => {
            input.dropdown.style.display = 'none';
            this.validateOnBlur(input);
        }, 250);
    }

    // Fetch registration numbers matching a (possibly partial) query.
    async fetchMatches(query, project) {
        try {
            const params = new URLSearchParams({
                q: query, limit: this.options.maxSuggestions,
                ...(project && { project })
            });
            const resp = await fetch(`${this.options.apiEndpoint}?${params}`, {
                credentials: 'same-origin', cache: 'no-store'
            });
            const data = await resp.json();
            return (data.success && Array.isArray(data.suggestions)) ? data.suggestions : [];
        } catch (e) {
            return [];
        }
    }

    // Resolve a field for submission. Returns a Promise<boolean> and, on a
    // single partial match, rewrites the field to the full registration number.
    resolveField(input) {
        const val = (input.value || '').trim().toUpperCase();
        const project = input.getAttribute('data-project') || '';
        return this.fetchMatches(val, project).then(matches => {
            const upper = matches.map(m => (m || '').toUpperCase());

            // Already a full registration number.
            if (upper.includes(val)) {
                this.setInputValid(input, true);
                return true;
            }
            // Exactly one candidate — auto-complete to it.
            if (matches.length === 1) {
                input.value = matches[0];
                this.setInputValid(input, true);
                return true;
            }
            // Several candidates — user must disambiguate.
            if (matches.length > 1) {
                this.setInputValid(input, false);
                this.showInvalidMessage(input, `Multiple vehicles match "${val}". Please pick one from the suggestions.`);
                return false;
            }
            // No match at all.
            this.setInputValid(input, false);
            return this.offerOtherProject(input, val).then(found => {
                if (!found) this.showInvalidMessage(input, `"${val}" is not a valid vehicle in this project.`);
                return false;
            });
        });
    }

    // The number may belong to another project the user can open: offer a one-click switch.
    // Returns Promise<boolean>: true when the offer is shown (so no plain "not valid" message).
    offerOtherProject(input, val) {
        if (input.getAttribute('data-project')) return Promise.resolve(false);   // pinned to one project
        // Only a complete number can match another project's vehicle; skip half-typed values.
        if (val.length < this.options.otherProjectsMinChars) return Promise.resolve(false);

        // One call per number: blur and submit often ask for the same value within moments.
        this._otherProjectsCache = this._otherProjectsCache || new Map();
        const cached = this._otherProjectsCache.get(val);
        let lookup;
        if (cached && Date.now() - cached.at < this.options.otherProjectsCacheMs) {
            lookup = cached.promise;
        } else {
            const params = new URLSearchParams({ registration_number: val });
            lookup = fetch(`${this.options.otherProjectsEndpoint}?${params}`, { credentials: 'same-origin', cache: 'no-store' })
                .then(r => {
                    if (!r.ok) console.warn('[vehicle switch] lookup failed with HTTP', r.status, '- is the server running the latest code?');
                    return r.json();
                })
                .then(data => (data && data.success && data.projects) || [])
                .catch(() => { this._otherProjectsCache.delete(val); return []; });   // a failure is not remembered
            this._otherProjectsCache.set(val, { at: Date.now(), promise: lookup });
        }
        return lookup.then(projects => {
            if ((input.value || '').trim().toUpperCase() !== val) return false;   // edited meanwhile
            if (!projects.length) return false;
            this.showSwitchOffer(input, val, projects);
            return true;
        });
    }

    showSwitchOffer(input, val, projects) {
        this.showInvalidMessage(input, '');
        const msg = input._vsErrorEl;
        msg.textContent = '';
        const lead = document.createElement('span');
        lead.textContent = `${val} is not in this project. It is in `;
        msg.appendChild(lead);
        projects.forEach((p, i) => {
            if (i) msg.appendChild(document.createTextNode(' '));
            const btn = document.createElement('button');
            btn.type = 'button';
            btn.textContent = `Switch to ${p.label}`;
            btn.style.cssText = 'margin-left:4px;padding:2px 8px;border-radius:6px;border:1px solid #2563eb;' +
                'background:#2563eb;color:#fff;font-size:12px;font-weight:600;cursor:pointer;';
            btn.addEventListener('mousedown', e => e.preventDefault());   // keep the input from losing focus first
            btn.addEventListener('click', () => this.switchProjectAndRun(input, val, p));
            msg.appendChild(btn);
        });
    }

    // Open this same page in the other project, with the form's values (the vehicle included).
    switchProjectAndRun(input, val, project) {
        const base = this.getApiBasePath();                       // e.g. "/ultratech/"
        const target = `/${project.slug}/`;
        const form = input.closest('form');
        let path = (form && form.getAttribute('action')) || window.location.pathname;
        if (path.startsWith('http')) { try { path = new URL(path).pathname; } catch (_) {} }
        if (base !== '/' && path.startsWith(base)) path = target + path.slice(base.length);
        else if (base === '/') path = target + path.replace(/^\//, '');

        const params = new URLSearchParams();
        if (form) {
            new FormData(form).forEach((v, k) => {
                if (typeof v === 'string' && k !== 'csrfmiddlewaretoken' && v !== '') params.set(k, v);
            });
        } else {
            new URLSearchParams(window.location.search).forEach((v, k) => params.set(k, v));
        }
        params.set(input.getAttribute('name') || 'registration_number', val);
        window.location.href = path + (params.toString() ? '?' + params.toString() : '');
    }

    validateOnBlur(input) {
        const val = (input.value || '').trim().toUpperCase();
        if (!val) { this.setInputValid(input, null); return; }

        // A value that resolves to an exact or single match is considered valid
        // (the actual auto-complete happens on submit, not on blur).
        this.fetchMatches(val, input.getAttribute('data-project') || '').then(matches => {
            // Guard: user may have changed the value while we were waiting.
            if ((input.value || '').trim().toUpperCase() !== val) return;
            const upper = matches.map(m => (m || '').toUpperCase());
            const ok = upper.includes(val) || matches.length === 1;
            this.setInputValid(input, ok);
            if (!ok && matches.length === 0) {
                // Say why the field is red, then upgrade the message if another project has it.
                this.showInvalidMessage(input, `"${val}" is not a valid vehicle in this project.`);
                this.offerOtherProject(input, val);
            }
        });
    }

    setInputValid(input, valid) {
        input._validState = valid;
        if (valid === false) {
            input.style.borderColor = '#ef4444';
            input.style.boxShadow = '0 0 0 1px #ef4444';
            input.title = 'Vehicle not found in this project';
        } else {
            input.style.borderColor = '';
            input.style.boxShadow = '';
            input.title = '';
            this.hideInvalidMessage(input);
        }
    }

    showInvalidMessage(input, text) {
        let msg = input._vsErrorEl;
        if (!msg) {
            msg = document.createElement('p');
            msg.className = 'vehicle-suggester-error';
            msg.style.color = '#ef4444';
            msg.style.fontSize = '12px';
            msg.style.marginTop = '4px';
            input._vsErrorEl = msg;
            (input.parentElement || input).appendChild(msg);
        }
        msg.textContent = text || `${input.value.trim()} is not a valid vehicle in this project.`;
        msg.style.display = 'block';
    }

    hideInvalidMessage(input) {
        if (input._vsErrorEl) input._vsErrorEl.style.display = 'none';
    }
    
    handleKeydown(e) {
        const input = e.target;
        const dropdown = input.dropdown;
        const items = dropdown.querySelectorAll('.suggestion-item');
        
        if (items.length === 0) return;
        
        const active = dropdown.querySelector('.suggestion-item.active');
        
        switch(e.key) {
            case 'ArrowDown':
                e.preventDefault();
                if (!active) {
                    items[0].classList.add('active');
                } else {
                    const nextItem = active.nextElementSibling;
                    if (nextItem) {
                        active.classList.remove('active');
                        nextItem.classList.add('active');
                    }
                }
                break;
                
            case 'ArrowUp':
                e.preventDefault();
                if (active) {
                    const prevItem = active.previousElementSibling;
                    if (prevItem) {
                        active.classList.remove('active');
                        prevItem.classList.add('active');
                    } else {
                        active.classList.remove('active');
                    }
                }
                break;
                
            case 'Enter':
                e.preventDefault();
                if (active) {
                    active.click();
                }
                break;
                
            case 'Escape':
                dropdown.style.display = 'none';
                break;
        }
    }

    scheduleAutoFill(input, query) {
        if (this.autofillTimers.has(input)) {
            clearTimeout(this.autofillTimers.get(input));
        }

        const timer = setTimeout(() => {
            this.fetchVehicleInfo(input, query);
        }, Math.max(600, this.options.debounceMs * 2));

        this.autofillTimers.set(input, timer);
    }

    handleAutoFill(e) {
        const input = e.target;
        const query = input.value.trim();
        this.fetchVehicleInfo(input, query);
    }

    getVehicleFields(input) {
        const form = input.closest('form');
        if (!form) return {};

        return {
            modelSelect: form.querySelector('[name$="vehicle_model"]'),
            depotSelect: form.querySelector('[name$="project_depot"]')
        };
    }

    setSelectValue(select, value, label) {
        if (!select || !value) return;

        const exists = Array.from(select.options).some(opt => opt.value === value);
        if (!exists) {
            const option = document.createElement('option');
            option.value = value;
            option.textContent = label || value;
            select.appendChild(option);
        }

        select.value = value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
    }

    clearSelectValue(select) {
        if (!select) return;
        const emptyOption = Array.from(select.options).find(opt => opt.value === '');
        if (emptyOption) {
            select.value = '';
        }
        select.dispatchEvent(new Event('change', { bubbles: true }));
    }

    toggleSelects(selects, disabled) {
        if (selects.modelSelect) selects.modelSelect.disabled = disabled;
        if (selects.depotSelect) selects.depotSelect.disabled = disabled;
    }

    async fetchVehicleInfo(input, query) {
        const vehicleNumber = (query || '').trim();
        const selects = this.getVehicleFields(input);

        if (!selects.modelSelect && !selects.depotSelect) return;

        if (!vehicleNumber) {
            this.toggleSelects(selects, false);
            this.clearSelectValue(selects.modelSelect);
            this.clearSelectValue(selects.depotSelect);
            input.dataset.vehicleInfoValue = '';
            return;
        }

        if (input.dataset.vehicleInfoValue === vehicleNumber) return;
        input.dataset.vehicleInfoValue = vehicleNumber;

        try {
            const params = new URLSearchParams({ vehicle_number: vehicleNumber });
            const response = await fetch(`${this.options.vehicleInfoEndpoint}?${params}`);
            const data = await response.json();

            if (input.value.trim() !== vehicleNumber) {
                return;
            }

            if (data.success && data.data) {
                const modelValue = data.data.model || '';
                const depotValue = data.data.depot || '';

                this.setSelectValue(selects.modelSelect, modelValue, modelValue);
                this.setSelectValue(selects.depotSelect, depotValue, depotValue);
                this.toggleSelects(selects, true);
            } else {
                this.toggleSelects(selects, false);
                this.clearSelectValue(selects.modelSelect);
                this.clearSelectValue(selects.depotSelect);
            }
        } catch (error) {
            console.error('Error fetching vehicle info:', error);
            this.toggleSelects(selects, false);
        }
    }
    
    async fetchSuggestions(input, query) {
        try {
            const project = input.getAttribute('data-project') || '';
            const limit = this.options.maxSuggestions;
            
            const params = new URLSearchParams({
                q: query,
                limit: limit,
                ...(project && { project })
            });
            
            const response = await fetch(`${this.options.apiEndpoint}?${params}`, {
                cache: 'no-store',
                headers: {
                    'Cache-Control': 'no-cache',
                    Pragma: 'no-cache'
                }
            });
            const data = await response.json();
            
            if (data.success && data.suggestions.length > 0) {
                input._suggestions = data.suggestions;
                this.displaySuggestions(input, data.suggestions, query);
            } else {
                input._suggestions = [];
                input.dropdown.style.display = 'none';
            }
        } catch (error) {
            console.error('Error fetching suggestions:', error);
        }
    }
    
    displaySuggestions(input, suggestions, query) {
    const dropdown = input.dropdown;
    const colors = this.getThemeColors();

    dropdown.style.backgroundColor = colors.dropdownBg;
    dropdown.style.border = `1px solid ${colors.dropdownBorder}`;
    dropdown.innerHTML = '';
    
    suggestions.forEach((suggestion, index) => {
        const item = document.createElement('div');
        item.className = 'suggestion-item';
        item.style.padding = '8px 12px';
        item.style.cursor = 'pointer';
        item.style.borderBottom = `1px solid ${colors.itemBorder}`;
        item.style.fontSize = '14px';
        item.style.color = colors.itemText;
        
        // Highlight matching part
        const highlighted = this.highlightMatch(suggestion, query);
        item.innerHTML = highlighted;
        
        item.addEventListener('mouseenter', () => {
            document.querySelectorAll('.suggestion-item.active').forEach(el => {
                el.classList.remove('active');
                el.style.backgroundColor = 'transparent';
            });
            item.classList.add('active');
            item.style.backgroundColor = colors.activeBg;
        });

        // Use pointerdown so it fires before the input's blur event
        item.addEventListener('pointerdown', (e) => {
            e.preventDefault(); // prevents input blur from closing dropdown first
            input.value = suggestion;
            dropdown.style.display = 'none';
            this.setInputValid(input, true);
            input.dispatchEvent(new Event('change', { bubbles: true }));
        });

        item.addEventListener('mouseover', () => {
            if (!item.classList.contains('active')) {
                item.style.backgroundColor = colors.itemHoverBg;
            }
        });
        
        item.addEventListener('mouseout', () => {
            if (!item.classList.contains('active')) {
                item.style.backgroundColor = 'transparent';
            }
        });
        
        dropdown.appendChild(item);
    });
    
    dropdown.style.display = 'block';
}
    
    highlightMatch(text, query) {
        const regex = new RegExp(`(${query})`, 'gi');
        const colors = this.getThemeColors();
        return text.replace(regex, `<span class="${this.options.highlightClass}" style="font-weight: bold; color: ${colors.highlight};">$1</span>`);
    }
    
    /**
     * Validate if a vehicle exists in the active project
     */
    async validateVehicleNumber(registrationNumber, project = '') {
        try {
            const params = new URLSearchParams({
                registration_number: registrationNumber,
                ...(project && { project })
            });
            
            const response = await fetch(`${this.options.validationEndpoint}?${params}`);
            const data = await response.json();
            
            return data.valid;
        } catch (error) {
            console.error('Error validating vehicle:', error);
            return false;
        }
    }
}

// Auto-initialize on DOM ready
document.addEventListener('DOMContentLoaded', () => {
    if (document.querySelectorAll('[data-vehicle-suggester]').length > 0) {
        new VehicleSuggester();
    }
});
