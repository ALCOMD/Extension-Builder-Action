import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const root = resolve(process.argv[2]);
const directory = JSON.parse(await readFile(resolve(root, 'index.json')));
const browser = await chromium.launch();
try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/*', async route => {
        const url = new URL(route.request().url());
        if (url.origin !== 'https://directory.test') return route.abort();
        const name = url.pathname.slice(1) || 'index.html';
        if (!/^[a-z0-9._/-]+$/i.test(name) || name.includes('..')) return route.abort();
        await route.fulfill({ path: resolve(root, name) });
    });
    await page.goto('https://directory.test/');
    page.setDefaultTimeout(5000);
    await page.locator('.extension-row').first().waitFor();
    const rows = page.locator('.extension-row');
    assert.equal(await rows.count(), directory.extensions.length);
    const info = page.locator('#listing-info-button');
    assert.equal(await info.isVisible(), Boolean(directory.infoLink));
    if (directory.infoLink) assert.equal(await info.getAttribute('href'), directory.infoLink.url);
    assert.equal(await page.locator('.desktop-list-viewport').getAttribute('data-scroll-mode'), 'page');
    let count = 0;
    for (const language of ['en-US', 'ja-JP', 'ko-KR', 'zh-TW', 'zh-CN']) {
        for (const mode of ['light', 'dark']) {
            await page.evaluate(([language, mode]) => {
                listingPreferences.set('language', language);
                listingPreferences.set('appearance', mode);
            }, [language, mode]);
            await page.reload();
            await rows.first().waitFor();
            assert.equal(await page.locator('html').getAttribute('lang'), language);
            assert.equal(await page.evaluate(() => listingPreferences.get('appearance')), mode);
            for (const width of [320, 375, 480, 560, 640, 800, 1280]) {
                await page.setViewportSize({ width, height: 780 });
                const result = await rows.evaluateAll(rows => rows.map(row => {
                    const actions = [...row.querySelectorAll('.extension-actions > div > *')];
                    const boxes = actions.map(button => button.getBoundingClientRect());
                    const description = row.querySelector('.extension-description');
                    return {
                        visible: boxes.every(b => b.width > 0 && b.left >= 0 && b.right <= innerWidth + 1),
                        aligned: boxes.every(b => Math.abs(b.top + b.height / 2 - boxes[0].top - boxes[0].height / 2) < 2),
                        singleLine: getComputedStyle(description).whiteSpace === 'nowrap',
                        fits: document.documentElement.scrollWidth <= innerWidth,
                        source: new URL(actions[0].href).searchParams.get('url')
                    };
                }));
                for (const [i, row] of result.entries()) {
                    assert.equal(row.source, directory.extensions[i].sourceUrl);
                    assert(row.visible && row.aligned && row.singleLine && row.fits,
                        JSON.stringify({ width, language, mode, row }));
                }
                count++;
            }
        }
    }
    await rows.first().locator('.show-details').click();
    assert.equal(await page.locator('#details-source').evaluate(field => field.value), directory.extensions[0].sourceUrl);
    assert.deepEqual(errors, []);
    console.log(count + ' layouts passed');
} finally {
    await browser.close();
}
