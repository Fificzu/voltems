/**
 * Screenshot gallery: device tabs and a <dialog> viewer (Esc, backdrop, arrows). Thumbnails are
 * plain links to the image, so without JS they still open the full screenshot.
 */
import { t } from "./i18n/i18n";

export function wireGalleryTabs(root: ParentNode = document): void {
    for (const tablist of root.querySelectorAll<HTMLElement>("[data-tabs]")) {
        const tabs = [...tablist.querySelectorAll<HTMLButtonElement>("[role=tab]")];
        const show = (tab: HTMLButtonElement, focus = false) => {
            for (const other of tabs) {
                const selected = other === tab;
                other.setAttribute("aria-selected", String(selected));
                other.tabIndex = selected ? 0 : -1;
                const panel = document.getElementById(other.getAttribute("aria-controls") ?? "");
                if (panel) panel.hidden = !selected;
            }
            if (focus) tab.focus();
        };
        tabs.forEach((tab, i) => {
            tab.addEventListener("click", () => show(tab));
            tab.addEventListener("keydown", (e) => {
                const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
                if (!step) return;
                e.preventDefault();
                const next = tabs[(i + step + tabs.length) % tabs.length];
                if (next) show(next, true);
            });
        });
    }
}

export function wireLightbox(root: ParentNode = document): void {
    const dialog = document.createElement("dialog");
    dialog.className = "lightbox";
    const figure = document.createElement("figure");
    const img = document.createElement("img");
    img.alt = "";
    const caption = document.createElement("figcaption");
    figure.append(img, caption);
    const button = (cls: string, label: string, text: string) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = cls;
        b.setAttribute("aria-label", label);
        b.textContent = text;
        return b;
    };
    const close = button("lightbox-close", t("gallery.close"), "×");
    const prev = button("lightbox-prev", t("gallery.previous"), "‹");
    const next = button("lightbox-next", t("gallery.next"), "›");
    dialog.append(figure, prev, next, close);
    document.body.append(dialog);

    let group: HTMLAnchorElement[] = [];
    let index = 0;
    const show = (i: number) => {
        const link = group[(i + group.length) % group.length];
        if (!link) return;
        index = group.indexOf(link);
        img.src = link.href;
        img.alt = link.querySelector("img")?.alt ?? "";
        caption.textContent = link.dataset.caption ?? img.alt;
        dialog.dataset.device = link.dataset.device ?? "";
    };

    for (const link of root.querySelectorAll<HTMLAnchorElement>("a[data-lightbox]")) {
        link.addEventListener("click", (e) => {
            e.preventDefault();
            group = [
                ...document.querySelectorAll<HTMLAnchorElement>(
                    `a[data-lightbox="${link.dataset.lightbox}"]`,
                ),
            ];
            show(group.indexOf(link));
            dialog.showModal();
        });
    }
    close.addEventListener("click", () => dialog.close());
    prev.addEventListener("click", () => show(index - 1));
    next.addEventListener("click", () => show(index + 1));
    dialog.addEventListener("click", (e) => {
        if (e.target === dialog) dialog.close();
    });
    dialog.addEventListener("keydown", (e) => {
        if (e.key === "ArrowLeft") show(index - 1);
        if (e.key === "ArrowRight") show(index + 1);
    });
}
