import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { materialThemeStyles } from '../tools/material-theme.mjs';

const root = fileURLToPath(new URL('..', import.meta.url));

async function render(theme) {
    const output = await mkdtemp(join(tmpdir(), 'extension-theme-'));
    try {
        const data = JSON.stringify(JSON.stringify({ theme }));
        await writeFile(join(output, 'app.js'), `const listing = JSON.parse(${data});\n`);
        return await materialThemeStyles(root, output);
    } finally {
        await rm(output, { recursive: true, force: true });
    }
}

test('omitted, empty and explicit default themes use the baseline stylesheet', async () => {
    const baseline = await readFile(join(root, 'site/material-theme.css'), 'utf8');
    assert.equal(await render(), baseline);
    assert.equal(await render({}), baseline);
    assert.equal(await render({ color: '#6CB6FF', variant: 'vibrant' }), baseline);
});

test('a seed alone selects Tonal Spot for both light and dark colors', async () => {
    const color = '#5AC4A3';
    const css = await render({ color });
    assert.equal(css, await render({ color, variant: 'tonal-spot' }));
    assert.ok(css.includes('--md-sys-color-primary: light-dark(#156b54, #88d6ba);'));
    assert.notEqual(css, await render({ color, variant: 'vibrant' }));
});

test('a variant requires a color and invalid values are rejected', async () => {
    await assert.rejects(render({ variant: 'neutral' }), /theme\.color is required/);
    await assert.rejects(render({ color: null }), /#RRGGBB/);
    await assert.rejects(render({ color: '#123456', variant: null }), /theme\.variant/);
    await assert.rejects(render({ seed: '#123456' }), /only color and variant/);
});
