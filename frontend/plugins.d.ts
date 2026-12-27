import type { Plugin } from "vite";

export function early(api: string): Plugin;
export function packed(): Plugin;
