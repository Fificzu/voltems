/** Injected by Vite from custom_components/voltems/manifest.json. */
declare const __VOLTEMS_VERSION__: string;

/** Images imported with `?inline` become data URIs in the single panel bundle. */
declare module "*.png?inline" {
    const src: string;
    export default src;
}
