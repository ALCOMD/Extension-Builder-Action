// Load the color mode before stylesheets to avoid flashing the system palette.
const listingPreferences = (() => {
    const prefix = `alcomd-listing:${new URL('.', document.currentScript.src).pathname}:`;
    const root = document.documentElement;
    const colorScheme = document.querySelector('meta[name="color-scheme"]');
    const favicon = document.querySelector('link[rel="icon"][data-dark-href]');
    const systemColorScheme = window.matchMedia('(prefers-color-scheme: dark)');
    const options = {
        appearance: ['system', 'light', 'dark'],
        language: ['system', 'en-US', 'zh-CN', 'ja-JP', 'ko-KR', 'zh-TW'],
    };

    function load(key) {
        try {
            const saved = localStorage.getItem(prefix + key);
            if (options[key].includes(saved)) return saved;
        } catch {
            // Storage may be disabled by the browser.
        }
        return 'system';
    }

    const values = { appearance: load('appearance'), language: load('language') };
    function updateFavicon() {
        if (!favicon) return;
        const mode = values.appearance;
        const dark = mode === 'dark' || (mode === 'system' && systemColorScheme.matches);
        const href = dark ? favicon.dataset.darkHref : favicon.dataset.lightHref;
        if (favicon.getAttribute('href') !== href) favicon.setAttribute('href', href);
    }

    function apply(key, value) {
        values[key] = value;
        if (key !== 'appearance') return;
        root.dataset.appearance = value;
        colorScheme.content = value === 'system' ? 'light dark' : value;
        updateFavicon();
    }

    apply('appearance', values.appearance);
    systemColorScheme.addEventListener('change', () => {
        if (values.appearance === 'system') updateFavicon();
    });
    window.addEventListener('storage', event => {
        if (!event.key?.startsWith(prefix)) return;
        const key = event.key.slice(prefix.length);
        if (!Object.hasOwn(options, key)) return;
        const value = options[key].includes(event.newValue) ? event.newValue : 'system';
        if (value === values[key]) return;
        apply(key, value);
        window.dispatchEvent(new CustomEvent('listing-preference-change', { detail: key }));
    });

    return {
        get: key => values[key],
        set(key, value) {
            if (!options[key].includes(value)) return;
            apply(key, value);
            try {
                if (value === 'system') localStorage.removeItem(prefix + key);
                else localStorage.setItem(prefix + key, value);
            } catch {
                // The current page can still apply the preference.
            }
        },
    };
})();
