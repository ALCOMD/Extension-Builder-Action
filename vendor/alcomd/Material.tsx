import { createElement, type ButtonHTMLAttributes } from 'react';
import { resolveIconGeometry, type IconAsset } from './icons';

export function Button({ variant, className, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant: 'text' }) {
    return createElement(`md-${variant}-button`, { ...props, className: `alcomd-button--standard ${className ?? ''}` });
}

export function Icon({ asset, size }: { asset: IconAsset; size: 20 }) {
    const { viewBox, path } = resolveIconGeometry(asset);
    return createElement('md-icon', { 'aria-hidden': true, className: 'alcomd-icon' },
        <svg width={size} height={size} viewBox={viewBox} aria-hidden="true" focusable="false"><path d={path} /></svg>);
}

export function Progress({ label }: { label: string }) {
    return createElement('md-linear-progress', { 'aria-label': label, indeterminate: true });
}
