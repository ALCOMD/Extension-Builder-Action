import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { build } from 'esbuild';

const variants = new Set([
    'tonal-spot', 'fidelity', 'monochrome', 'neutral', 'vibrant',
    'expressive', 'content', 'rainbow', 'fruit-salad',
]);

async function readListingTheme(directory) {
    let source;
    try {
        source = await readFile(join(directory, 'app.js'), 'utf8');
    } catch (error) {
        if (error.code === 'ENOENT') return undefined;
        throw error;
    }
    const moduleData = source.split('\n', 1)[0].trimEnd().match(/^const listing = JSON\.parse\((.+)\);$/u);
    if (!moduleData) {
        throw new Error('app.js must begin with the listing data');
    }
    const listing = JSON.parse(JSON.parse(moduleData[1]));
    if (listing === null || typeof listing !== 'object' || Array.isArray(listing)) {
        throw new Error('app.js must begin with the listing data');
    }
    return listing.theme;
}

export async function materialThemeStyles(root, output) {
    const [baseline, theme] = await Promise.all([
        readFile(join(root, 'site', 'material-theme.css'), 'utf8'),
        readListingTheme(output),
    ]);
    if (theme === undefined) return baseline;
    if (theme === null || typeof theme !== 'object' || Array.isArray(theme)
        || Object.keys(theme).some(key => key !== 'color' && key !== 'variant')) {
        throw new Error('theme must be an object containing only color and variant');
    }
    if (Object.keys(theme).length === 0) return baseline;
    if (!Object.hasOwn(theme, 'color')) {
        throw new Error('theme.color is required when theme.variant is set');
    }
    // The color utility package uses extensionless ESM imports.
    const { outputFiles: [bundle] } = await build({
        absWorkingDir: root,
        entryPoints: ['vendor/alcomd/theme.ts'],
        bundle: true,
        format: 'esm',
        platform: 'node',
        write: false,
    });
    const { defaultAppearance, themeColorRoles } = await import(
        `data:text/javascript;base64,${Buffer.from(bundle.contents).toString('base64')}`
    );
    const color = theme.color;
    const variant = Object.hasOwn(theme, 'variant') ? theme.variant : 'tonal-spot';
    if (typeof color !== 'string' || !/^#[0-9a-f]{6}$/iu.test(color)) {
        throw new Error('theme.color must be a #RRGGBB color');
    }
    if (!variants.has(variant)) {
        throw new Error(`theme.variant must be one of: ${[...variants].join(', ')}`);
    }
    if (color.toUpperCase() === defaultAppearance.sourceColor && variant === defaultAppearance.scheme) {
        return baseline;
    }

    const light = themeColorRoles(color, false, variant);
    const dark = themeColorRoles(color, true, variant);
    const declarations = Object.entries(light).map(([role, lightColor]) =>
        `    --md-sys-color-${role}: light-dark(${lightColor}, ${dark[role]});`
    );
    return `${baseline.trimEnd()}\n\n:root {\n${declarations.join('\n')}\n}\n`;
}
