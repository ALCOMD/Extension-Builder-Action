import { createElement, createRoot, DesktopList, flushSync } from './material.js';
import { createTranslator, resolveLocale } from './messages.js';

const toolbar = document.querySelector('#listing-toolbar');
const preferenceMenus = toolbar.querySelectorAll('[data-preference]');
const details = document.querySelector('#extension-details');
const detailsSource = document.querySelector('#details-source');
const detailsStatus = document.querySelector('#details-status');
const menu = document.querySelector('#extension-menu');
const download = document.querySelector('#download-extension');
const directory = createRoot(document.querySelector('#extension-directory'));
const regionSubtag = /^([a-z]{2,3}(?:-[a-z]{3}){0,3}|[a-z]{4,8})(-[a-z]{4})?-(?:[a-z]{2}|[0-9]{3})(?=-|$)/;
let locale;
let t;
let openExtension;

// Material Web can mark the dialog as scrollable before its first overflow observation.
const detailScrollStyles = new CSSStyleSheet();
detailScrollStyles.replaceSync('.scrollable .scroller { overflow-y: auto; }');
details.shadowRoot.adoptedStyleSheets.push(detailScrollStyles);

function setText(parent, selector, text) {
    const element = parent.querySelector(selector);
    element.textContent = text;
    element.hidden = !text;
}

function localizedText(record, key) {
    const requested = locale.toLowerCase();
    const regionalGroup = requested.replace(regionSubtag, '$1$2-*');
    let fallback;
    for (const [audience, values] of Object.entries(record.localizations ?? {})) {
        const text = values?.[key];
        if (typeof text !== 'string' || !text.trim()) continue;
        const tag = audience.toLowerCase();
        if (tag === requested) return text;
        if (tag.replace(regionSubtag, '$1$2-*') === regionalGroup && (!fallback || tag < fallback.tag)) {
            fallback = { text, tag };
        }
    }
    return fallback?.text ?? record[key];
}

function externalUrl(value) {
    if (!value || /[\u0000-\u0020\u007f\\]/u.test(value)) return '';
    try {
        const url = new URL(value);
        return (url.protocol === 'https:' || url.protocol === 'http:') && !url.username && !url.password ? url.href : '';
    } catch {
        return '';
    }
}

function renderOptionalLink(selector, text, href) {
    const section = details.querySelector(selector);
    const label = section.querySelector('span');
    const anchor = section.querySelector('a');
    section.hidden = !text;
    label.hidden = Boolean(href);
    label.textContent = text;
    anchor.hidden = !href;
    anchor.textContent = text;
    if (href) anchor.href = href;
    else anchor.removeAttribute('href');
}

function renderDetailsList(selector, values) {
    const section = details.querySelector(selector);
    section.querySelector('ul').replaceChildren(...values.map(value => {
        const item = document.createElement('li');
        item.textContent = value;
        return item;
    }));
    section.hidden = values.length === 0;
}

function renderDetails(extension) {
    const name = localizedText(extension, 'displayName');
    const description = localizedText(extension, 'description');
    details.ariaLabel = name;
    setText(details, '#details-title', name);
    setText(details, '#details-description', description);
    details.querySelector('#details-information').hidden = !description;
    setText(details, '#details-id', extension.id);
    setText(details, '#details-version', `v${extension.version}`);
    renderOptionalLink('#details-author', extension.author?.name, externalUrl(extension.author?.url));
    renderDetailsList('#details-keywords', extension.keywords ?? []);
    const licenseUrl = externalUrl(extension.licensesUrl);
    renderOptionalLink('#details-license', extension.license || (licenseUrl ? t('View license') : ''), licenseUrl);
    detailsSource.value = extension.sourceUrl;
}

function showDetails(extension) {
    openExtension = extension;
    renderDetails(extension);
    detailsStatus.textContent = '';
    details.show();
}

menu.addEventListener('closed', () => menu.anchorElement?.setAttribute('aria-expanded', 'false'));

function rowIcon(name) {
    return createElement('md-icon', null, createElement('svg', { 'aria-hidden': true },
        createElement('use', { href: `#icon-${name}` })));
}

function showActions(anchor, extension) {
    menu.anchorElement?.setAttribute('aria-expanded', 'false');
    download.href = extension.downloadUrl;
    menu.anchorElement = anchor;
    anchor.setAttribute('aria-expanded', 'true');
    menu.show();
}

function extensionRow(extension) {
    const name = localizedText(extension, 'displayName');
    const description = localizedText(extension, 'description');
    const values = { name };
    const installLabel = t('Install {name} in ALCOMD', values);
    return {
        key: extension.id,
        className: 'extension-row',
        cells: [
            createElement('div', { className: 'extension-summary' },
                createElement('strong', { className: 'extension-name', lang: '' }, name),
                createElement('p', { className: 'extension-description', lang: '', hidden: !description }, description),
                createElement('code', { className: 'extension-id' }, extension.id)),
            createElement('div', null,
                createElement('md-filled-button', {
                    className: 'install-extension', href: extension.installUrl, 'aria-label': installLabel,
                }, t('Install')),
                createElement('md-icon-button', {
                    className: 'show-details', title: t('Extension information'), 'aria-label': t('Details for {name}', values),
                    'aria-haspopup': 'dialog', 'aria-controls': 'extension-details', onClick: () => showDetails(extension),
                }, rowIcon('info')),
                createElement('md-icon-button', {
                    className: 'show-menu', title: t('More actions for {name}', values), 'aria-label': t('More actions for {name}', values),
                    'aria-haspopup': 'menu', 'aria-controls': 'extension-menu', 'aria-expanded': 'false',
                    onClick: event => showActions(event.currentTarget, extension),
                }, rowIcon('more'))),
        ],
    };
}

const search = document.querySelector('#extension-search');

function renderDirectory() {
    if (menu.open) menu.close();
    const query = search.value.trim().toLowerCase();
    const columns = [
        { key: 'name', header: t('Name'), className: 'extension-name-cell' },
        { key: 'actions', header: createElement('span', { className: 'visually-hidden' }, t('Actions')), className: 'extension-actions', width: 'var(--extension-actions-width)' },
    ];
    const rows = listing.extensions.filter(extension =>
        [localizedText(extension, 'displayName'), extension.displayName, extension.id]
            .some(value => value.toLowerCase().includes(query)));
    directory.render(createElement(DesktopList, {
        label: t('Extensions'), className: 'listing-desktop-list', sizing: 'fixed', scrollMode: 'page', columns,
        emptyMessage: createElement('span', { role: 'status' }, t('No matching extensions.')),
        rows: rows.map(extensionRow),
    }));
}

function renderLanguage() {
    locale = resolveLocale(listingPreferences.get('language'));
    t = createTranslator(locale);
    document.documentElement.lang = locale;
    const title = localizedText(listing, 'name');
    document.title = title;
    setText(document, '#listing-title', title);
    setText(document, '#listing-description', localizedText(listing, 'description'));
    for (const element of document.querySelectorAll('[data-i18n]')) {
        element.textContent = t(element.dataset.i18n);
    }
    for (const element of document.querySelectorAll('[data-i18n-label]')) {
        const label = t(element.dataset.i18nLabel);
        element.setAttribute(element.hasAttribute('label') ? 'label' : 'aria-label', label);
        if (element.hasAttribute('title')) element.title = label;
    }
    const publisherName = document.querySelector('#publisher-name');
    const [before, after] = t('Published by {publisher}').split('{publisher}');
    publisherName.parentElement.replaceChildren(before, publisherName, after);
    if (details.open && openExtension) renderDetails(openExtension);
    detailsStatus.textContent = '';
    renderDirectory();
}

function syncPreferenceMenus() {
    for (const control of preferenceMenus) {
        const value = listingPreferences.get(control.dataset.preference);
        for (const option of control.querySelectorAll('md-menu-item')) {
            option.selected = option.dataset.value === value;
            option.setAttribute('aria-selected', String(option.selected));
        }
    }
}

for (const control of preferenceMenus) {
    const button = document.getElementById(control.getAttribute('anchor'));
    button.addEventListener('click', () => { control.open = !control.open; });
    control.addEventListener('opening', () => button.setAttribute('aria-expanded', 'true'));
    control.addEventListener('closing', () => button.setAttribute('aria-expanded', 'false'));
    control.addEventListener('close-menu', event => {
        const { reason, itemPath } = event.detail;
        const keyboardSelection = reason.kind === 'keydown' && (reason.key === 'Enter' || reason.key === 'Space');
        const selected = reason.kind === 'click-selection' || keyboardSelection;
        if (selected || (reason.kind === 'keydown' && reason.key === 'Escape')) {
            control.addEventListener('closed', () => button.focus(), { once: true });
        }
        if (!selected) return;
        const key = control.dataset.preference;
        listingPreferences.set(key, itemPath[0].dataset.value);
        if (key === 'language') renderLanguage();
        syncPreferenceMenus();
    }, { capture: true });
}

window.addEventListener('languagechange', () => {
    if (listingPreferences.get('language') === 'system') renderLanguage();
});
window.addEventListener('listing-preference-change', event => {
    if (event.detail === 'language') renderLanguage();
    syncPreferenceMenus();
});

search.addEventListener('input', renderDirectory);
// Commit the initial list before the render-blocking entry module finishes.
flushSync(renderLanguage);
syncPreferenceMenus();
toolbar.hidden = false;

details.querySelector('[data-close]').addEventListener('click', () => details.close());
details.addEventListener('closed', () => { openExtension = undefined; });

let resetCopyStatus;
document.querySelector('#copy-details-source').addEventListener('click', async () => {
    clearTimeout(resetCopyStatus);
    try {
        await navigator.clipboard.writeText(detailsSource.value);
        detailsStatus.textContent = t('URL copied.');
    } catch {
        detailsSource.select();
        detailsStatus.textContent = t('Copy the selected source URL manually.');
    }
    resetCopyStatus = setTimeout(() => { detailsStatus.textContent = ''; }, 5000);
});
