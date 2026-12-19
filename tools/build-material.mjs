import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';
import { materialThemeStyles } from './material-theme.mjs';

const [directory] = process.argv.slice(2);
if (process.argv.length !== 3 || !directory) {
    throw new Error('Usage: npm run build:material -- <output-directory>');
}

const root = fileURLToPath(new URL('..', import.meta.url));
const output = resolve(directory);
const themeStyles = await materialThemeStyles(root, output);
const result = await build({
    absWorkingDir: root,
    entryPoints: ['vendor/alcomd/bundle.ts'],
    outfile: join(output, 'material.js'),
    bundle: true,
    format: 'esm',
    jsx: 'automatic',
    minify: true,
    write: false,
    metafile: true,
    banner: { js: '/*! Licenses: material-licenses.txt */' },
    alias: {
        '@alcomd/ui': './vendor/alcomd/scrollbars.ts',
        '@alcomd/ui/icons': './vendor/alcomd/icons.ts',
    },
    plugins: [{
        name: 'alcomd-raw-assets',
        setup(build) {
            build.onResolve({ filter: /\?raw$/ }, async ({ path, resolveDir, kind }) => {
                const asset = await build.resolve(path.slice(0, -4), { resolveDir, kind });
                if (asset.errors.length) return { errors: asset.errors };
                return { path: asset.path, namespace: 'alcomd-raw' };
            });
            build.onLoad({ filter: /.*/, namespace: 'alcomd-raw' }, async ({ path }) => ({
                contents: await readFile(path, 'utf8'),
                loader: 'text',
            }));
        },
    }],
});

const packageDirectories = new Set();
for (const input of Object.keys(result.metafile.inputs)) {
    const path = input.replace(/^alcomd-raw:/, '').replaceAll('\\', '/');
    const directory = path.match(/^(.*node_modules\/(?:@[^/]+\/)?[^/]+)/)?.[1];
    if (directory) packageDirectories.add(resolve(root, directory));
}

const notices = [];
for (const file of ['LICENSE-MIT', 'LICENSE-APACHE', 'vendor/alcomd/SOURCE.md']) {
    notices.push(await readFile(join(root, file), 'utf8'));
}
notices.push('Third-party notices');
notices.unshift('SPDX-License-Identifier: MIT OR Apache-2.0');
for (const path of [...packageDirectories].sort()) {
    const { name, version } = JSON.parse(await readFile(join(path, 'package.json'), 'utf8'));
    const files = (await readdir(path)).filter(file => /^(?:licen[sc]e|notice|copyrightnotice)(?:\.(?:md|txt))?$/i.test(file));
    // This release omits the repository license from its npm tarball.
    if (!files.length && name === 'overlayscrollbars' && version === '2.17.0') {
        const license = await readFile(join(root, 'vendor/alcomd/OverlayScrollbars-2.17.0.LICENSE'), 'utf8');
        notices.push(`${name} ${version} — upstream LICENSE\n\n${license}`);
        continue;
    }
    if (!files.length) throw new Error(`Missing license for ${name}`);
    for (const file of files.sort()) {
        notices.push(`${name} ${version} — ${file}\n\n${await readFile(join(path, file), 'utf8')}`);
    }
}

await mkdir(output, { recursive: true });
await writeFile(join(output, 'material-theme.css'), themeStyles);
await writeFile(join(output, 'material-licenses.txt'), notices.join('\n\n'));
for (const file of result.outputFiles) {
    const name = file.path.endsWith('.css') ? 'desktop-list.css' : 'material.js';
    await writeFile(join(output, name), file.contents);
}
