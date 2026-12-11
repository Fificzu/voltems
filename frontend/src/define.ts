/** Define a custom element once; HA may load the bundle more than once (e.g. after reload). */
export function defineOnce(name: string, ctor: CustomElementConstructor): void {
    if (!customElements.get(name)) {
        customElements.define(name, ctor);
    }
}
