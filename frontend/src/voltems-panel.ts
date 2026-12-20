import { css, html, LitElement, nothing } from "lit";
import "./components/voltems-dock";
import "./components/voltems-header";
import "./components/voltems-icon";
import "./components/voltems-nav";
import "./components/voltems-overlay";
import { defineOnce } from "./define";
import { t } from "./i18n/i18n";
import { numberLocale, setNumberLocale } from "./lib/format";
import { describeIssue } from "./lib/issues";
import {
    DESKTOP_NAV,
    MORE_ITEMS,
    navigate,
    PHONE_NAV,
    pathForView,
    type ViewId,
    viewFromPath,
} from "./lib/navigation";
import { isDark, storedTheme, THEME_EVENT, type ThemeChoice } from "./lib/theme";
import { tokens } from "./styles/tokens";
import type { HomeAssistant, PanelInfo, PanelRoute, VoltemsPanelConfig } from "./types/hass";
import type { UnconfiguredPayload, VoltemsPayload } from "./types/payload";
import "./views/view-forecast";
import "./views/view-prices";
import "./views/view-log";
import "./views/view-setup";
import "./views/view-stats";
import "./views/view-schedule";
import "./views/view-settings";
import "./views/view-status";

/**
 * Every saved setting reloads the integration: for a moment no entry is loaded and the feed says
 * so. The panel keeps what it shows for this long, or the screen (and its scroll position) would
 * be replaced by "connecting" on every save. A failed setup still shows after it.
 */
export const RELOAD_GRACE_MS = 15_000;

/** What the setup screen shows once every required step is saved. */
const DONE_PAYLOAD: UnconfiguredPayload = {
    v: 1,
    configured: false,
    setup: { inverter: true, battery: true, tariff: true, installation: true },
};

/**
 * Root element registered by the backend (`panel_custom`, webcomponent `voltems-panel`).
 * HA sets `hass`, `narrow`, `route` and `panel`. Data arrives over `voltems/subscribe`.
 */
export class VoltemsPanel extends LitElement {
    static override properties = {
        hass: { attribute: false },
        narrow: { type: Boolean, reflect: true },
        route: { attribute: false },
        panel: { attribute: false },
        payload: { state: true },
        moreOpen: { state: true },
        issuesOpen: { state: true },
        theme: { state: true },
        finishing: { state: true },
    };

    declare hass: HomeAssistant | undefined;
    declare narrow: boolean;
    declare route: PanelRoute | undefined;
    declare panel: PanelInfo<Partial<VoltemsPanelConfig>> | undefined;
    declare payload: VoltemsPayload | undefined;
    declare moreOpen: boolean;
    declare issuesOpen: boolean;
    /**
     * This browser went through setup: once all required steps are saved, the setup screen stays
     * (the optional forecast can still be filled) until the user opens the panel.
     */
    declare finishing: boolean;
    /** Theme choice of this browser (D-142); "auto" follows HA. */
    declare theme: ThemeChoice;

    private readonly onTheme = (): void => {
        this.theme = storedTheme();
    };
    private unsubscribe: Promise<() => Promise<void>> | undefined;
    private unloadedTimer: number | undefined;
    /** Keeps the fixed dock centred over the panel area (HA's sidebar takes the left side). */
    private readonly resizeObserver = new ResizeObserver(() => this.placeDock());
    /**
     * The header's real height (it wraps chips onto a second row), for whatever sticks below it:
     * ``--vem-sticky-top``. The fixed ``--vem-header-height`` hid the top of such elements.
     */
    private readonly headerObserver = new ResizeObserver((entries) => {
        const height = entries[0]?.target.getBoundingClientRect().height;
        if (height) this.style.setProperty("--vem-sticky-top", `${Math.ceil(height) + 8}px`);
    });

    constructor() {
        super();
        this.hass = undefined;
        this.narrow = false;
        this.route = undefined;
        this.panel = undefined;
        this.payload = undefined;
        this.moreOpen = false;
        this.issuesOpen = false;
        this.theme = storedTheme();
        this.finishing = false;
    }

    override connectedCallback(): void {
        super.connectedCallback();
        this.subscribe();
        this.resizeObserver.observe(this);
        // Back in the page (HA keeps the panel element): watch the header again.
        if (this.hasUpdated) void this.updateComplete.then(() => this.observeHeader());
        window.addEventListener(THEME_EVENT, this.onTheme);
        window.addEventListener("storage", this.onTheme);
    }

    override disconnectedCallback(): void {
        super.disconnectedCallback();
        this.resizeObserver.disconnect();
        this.headerObserver.disconnect();
        window.removeEventListener(THEME_EVENT, this.onTheme);
        window.removeEventListener("storage", this.onTheme);
        window.clearTimeout(this.unloadedTimer);
        this.unloadedTimer = undefined;
        const pending = this.unsubscribe;
        this.unsubscribe = undefined;
        pending?.then((unsub) => unsub()).catch(() => undefined);
    }

    protected override willUpdate(changed: Map<string, unknown>): void {
        if (changed.has("hass")) {
            this.subscribe();
            setNumberLocale(this.locale);
        }
        if (changed.has("hass") || changed.has("theme")) {
            this.setAttribute("theme", this.dark ? "dark" : "light");
        }
    }

    private get dark(): boolean {
        return isDark(this.theme, this.hass?.themes?.darkMode);
    }

    protected override firstUpdated(): void {
        this.observeHeader();
    }

    private observeHeader(): void {
        const header = this.renderRoot.querySelector("voltems-header");
        if (header) this.headerObserver.observe(header);
    }

    private placeDock(): void {
        const rect = this.getBoundingClientRect();
        this.style.setProperty("--vem-panel-left", `${rect.left}px`);
        this.style.setProperty("--vem-panel-width", `${rect.width}px`);
    }

    private subscribe(): void {
        if (this.unsubscribe || !this.hass || !this.isConnected) return;
        this.unsubscribe = this.hass.connection.subscribeMessage<VoltemsPayload>(
            (payload) => this.receive(payload),
            { type: "voltems/subscribe" },
        );
        this.unsubscribe.catch((err: unknown) => {
            console.error("[voltems] subscribe failed", err);
            this.unsubscribe = undefined;
        });
    }

    /** Apply a feed message; "no entry loaded" after a loaded one waits out a reload. */
    private receive(payload: VoltemsPayload): void {
        window.clearTimeout(this.unloadedTimer);
        this.unloadedTimer = undefined;
        const previous = this.payload;
        const loadedBefore =
            previous !== undefined && (previous.configured || Boolean(previous.setup));
        if (payload.configured === false && !payload.setup && loadedBefore) {
            this.unloadedTimer = window.setTimeout(() => {
                this.unloadedTimer = undefined;
                this.payload = payload;
            }, RELOAD_GRACE_MS);
            return;
        }
        if (payload.configured === false && payload.setup) this.finishing = true;
        this.payload = payload;
    }

    private get view(): ViewId {
        return viewFromPath(this.route?.path);
    }

    private get bundleStale(): boolean {
        const backend = this.panel?.config?.version;
        return backend !== undefined && backend !== __VOLTEMS_VERSION__;
    }

    private get locale(): string | undefined {
        return numberLocale(this.hass?.locale);
    }

    private onNav(event: CustomEvent<{ view: ViewId }>): void {
        const view = event.detail.view;
        if (view === "more" && this.narrow) {
            this.moreOpen = true;
            return;
        }
        this.moreOpen = false;
        navigate(pathForView(this.route?.prefix ?? "/voltems", view));
    }

    private renderView() {
        const view = this.view;
        if (view === "status") {
            return html`<voltems-view-status
                .hass=${this.hass}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-status>`;
        }
        if (view === "prices") {
            return html`<voltems-view-prices
                .hass=${this.hass}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-prices>`;
        }
        if (view === "forecast") {
            return html`<voltems-view-forecast
                .hass=${this.hass}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-forecast>`;
        }
        if (view === "schedule") {
            return html`<voltems-view-schedule
                .hass=${this.hass}
                .prefix=${this.route?.prefix ?? "/voltems"}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-schedule>`;
        }
        if (view === "stats") {
            return html`<voltems-view-stats
                .hass=${this.hass}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-stats>`;
        }
        if (view === "log") {
            return html`<voltems-view-log
                .hass=${this.hass}
                .payload=${this.payload}
                .locale=${this.locale}
            ></voltems-view-log>`;
        }
        if (view === "settings") {
            return html`<voltems-view-settings
                .hass=${this.hass}
                .payload=${this.payload}
                .prefix=${this.route?.prefix ?? "/voltems"}
                .section=${(this.route?.path ?? "").split("/").filter(Boolean)[1]}
                .demo=${this.panel?.config?.demo === true}
            ></voltems-view-settings>`;
        }
        // Every view has its screen; a new ViewId fails to compile here until it gets one.
        const more: "more" = view;
        return html`<voltems-nav .items=${MORE_ITEMS} active=${more} @nav=${this.onNav}></voltems-nav>`;
    }

    private renderIssues() {
        const p = this.payload;
        const issues = p?.configured ? p.issues : [];
        return html`<voltems-overlay
            variant="modal"
            heading=${t("issues.title")}
            .open=${this.issuesOpen}
            @closed=${() => {
                this.issuesOpen = false;
            }}
        >
            ${
                issues.length === 0
                    ? html`<p>${t("issues.none")}</p>`
                    : html`<ul>
                          ${issues.map((i) => html`<li>${describeIssue(i)}</li>`)}
                      </ul>`
            }
        </voltems-overlay>`;
    }

    override render() {
        const narrow = this.narrow;
        const inMore = narrow && MORE_ITEMS.some((i) => i.id === this.view);
        // Until the inverter, battery and tariff are set, only the setup screen (D-080); after
        // the last required step it stays until the user opens the panel.
        const done = this.finishing && this.payload?.configured === true;
        const setup = (this.payload !== undefined && !this.payload.configured) || done;
        return html`<div class="main">
                <voltems-header
                    .narrow=${narrow}
                    .heading=${setup ? t("setup.title") : t(`nav.${this.view}`)}
                    .dark=${this.dark}
                    .payload=${this.payload}
                    .dev=${this.panel?.config?.dev === true}
                    .demo=${this.panel?.config?.demo === true}
                    .stale=${this.bundleStale}
                    @show-issues=${() => {
                        this.issuesOpen = true;
                    }}
                ></voltems-header>
                <main>
                    ${
                        setup
                            ? html`<voltems-view-setup
                                  .hass=${this.hass}
                                  .payload=${done ? DONE_PAYLOAD : this.payload}
                                  .done=${done}
                                  @finish=${() => {
                                      this.finishing = false;
                                  }}
                              ></voltems-view-setup>`
                            : this.renderView()
                    }
                </main>
            </div>
            ${
                setup
                    ? nothing
                    : html`<div class="dock">
                          <voltems-dock
                              .compact=${narrow}
                              .items=${narrow ? PHONE_NAV : DESKTOP_NAV}
                              .active=${inMore ? "more" : this.view}
                              @nav=${this.onNav}
                          ></voltems-dock>
                      </div>`
            }
            <voltems-overlay
                heading=${t("nav.more")}
                .open=${this.moreOpen}
                @closed=${() => {
                    this.moreOpen = false;
                }}
            >
                <voltems-nav .items=${MORE_ITEMS} .active=${this.view} @nav=${this.onNav}></voltems-nav>
            </voltems-overlay>
            ${this.renderIssues()}`;
    }

    static override styles = [
        tokens,
        css`
            :host {
                display: block;
                min-height: 100vh;
                min-height: 100dvh;
            }
            main {
                box-sizing: border-box;
                width: 100%;
                max-width: 1200px;
                margin: 0 auto;
                padding: var(--vem-space-4) var(--vem-space-4)
                    calc(var(--vem-dock-space) + env(safe-area-inset-bottom, 0px));
            }
            :host([narrow]) main {
                padding-left: var(--vem-space-3);
                padding-right: var(--vem-space-3);
            }
            .dock {
                position: fixed;
                bottom: calc(var(--vem-space-4) + env(safe-area-inset-bottom, 0px));
                left: var(--vem-panel-left, 0px);
                width: var(--vem-panel-width, 100%);
                display: flex;
                justify-content: center;
                padding: 0 var(--vem-space-3);
                box-sizing: border-box;
                z-index: 3;
                pointer-events: none;
            }
            :host([narrow]) voltems-dock {
                width: min(100%, 440px);
            }
            ul {
                margin: 0;
                padding-left: 20px;
                line-height: 1.6;
            }
        `,
    ];
}

defineOnce("voltems-panel", VoltemsPanel);
