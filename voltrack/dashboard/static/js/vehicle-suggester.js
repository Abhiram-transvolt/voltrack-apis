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
        this.options = {
            apiEndpoint: '/api/vehicle-suggestions/',
            validationEndpoint: '/api/validate-vehicle-number/',
            minChars: 1,
            debounceMs: 300,
            maxSuggestions: 10,
            dropdownClass: 'vehicle-suggester-dropdown',
            highlightClass: 'vehicle-suggester-highlight',
            ...options
        };
        
        this.debounceTimers = new Map();
        this.activeSuggesters = [];
        
        this.init();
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
        
        this.activeSuggesters.push(input);
    }
    
    handleInput(e) {
        const input = e.target;
        const query = input.value.trim();
        
        // Clear existing debounce timer
        if (this.debounceTimers.has(input)) {
            clearTimeout(this.debounceTimers.get(input));
        }
        
        if (query.length < this.options.minChars) {
            input.dropdown.style.display = 'none';
            return;
        }
        
        // Debounce API call
        const timer = setTimeout(() => {
            this.fetchSuggestions(input, query);
        }, this.options.debounceMs);
        
        this.debounceTimers.set(input, timer);
    }
    
    handleFocus(e) {
        const input = e.target;
        if (input.value.trim().length >= this.options.minChars) {
            input.dropdown.style.display = 'block';
        }
    }
    
    handleBlur(e) {
        const input = e.target;
        // Delay hiding to allow click on suggestion
        setTimeout(() => {
            input.dropdown.style.display = 'none';
        }, 200);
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
                this.displaySuggestions(input, data.suggestions, query);
            } else {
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

        // ✅ FIX: use pointerdown instead of click
        item.addEventListener('pointerdown', (e) => {
            e.preventDefault(); // prevents input blur
            input.value = suggestion;
            dropdown.style.display = 'none';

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
