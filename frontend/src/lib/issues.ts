/** Human-readable data issues from the backend's language-neutral codes (coordinator.describe_issue). */
import { lookup, t } from "../i18n/i18n";
import pl from "../i18n/pl.json";

/** "field_status:battery_soc:unavailable" | "stale" | "not_numeric:grid_import_energy" */
export function describeIssue(code: string): string {
    const [kind = "", field, status] = code.split(":");
    const fieldLabel = field ? (lookup(pl, `field.${field}`) ?? field) : "";
    if (kind === "field_status" && status) {
        return t("issues.field_status", {
            field: fieldLabel,
            status: lookup(pl, `field_status.${status}`) ?? status,
        });
    }
    if (lookup(pl, `issues.${kind}`) !== undefined) {
        return t(`issues.${kind}`, { field: fieldLabel });
    }
    return code;
}
